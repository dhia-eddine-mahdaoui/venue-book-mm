from __future__ import annotations

from dataclasses import dataclass, field, replace

from venue_book_mm.book import OrderBook
from venue_book_mm.aggregate import ArbSignal, Consolidated, consolidate
from venue_book_mm.market import IngestResult, Market, VenueState
from venue_book_mm.recorder import Recorder
from venue_book_mm.sim import Fill, PaperExchange, StatsTracker, summarize
from venue_book_mm.strategy import ASParams, Quote, VolEstimator, compute_quote
from venue_book_mm.types import Trade
from venue_book_mm.venues import BinanceSync, KrakenSync

DEFAULT_TAKER_BPS = {"binance": 1.0, "kraken": 1.0}  # assumed institutional tiers, override on the CLI


def make_market(taker_bps: dict[str, float] | None = None, kraken_depth: int = 25) -> Market:
    return Market(
        {"binance": BinanceSync(), "kraken": KrakenSync(depth=kraken_depth)},
        {**DEFAULT_TAKER_BPS, **(taker_bps or {})},
    )


class MarketMaker:
    """Glue between consolidated data, the A-S quoter and the paper exchange."""

    def __init__(
        self,
        params: ASParams,
        exchange: PaperExchange,
        quote_venue: str = "binance",
        requote_s: float = 0.25,
    ) -> None:
        self.params = params
        self.exchange = exchange
        self.quote_venue = quote_venue
        self.requote_s = requote_s
        self.vol = VolEstimator()
        self.stats = StatsTracker()
        self.quote: Quote | None = None
        self.fair: float | None = None  # consolidated mid: what we quote around
        self.mark: float | None = None  # quote-venue mid: what we could actually liquidate at
        self.last_fills: list[Fill] = []
        self._last_quote_ts = float("-inf")

    def step(self, now: float, cons: Consolidated | None, trades: list[Trade], book: OrderBook) -> None:
        for t in trades:
            if t.venue == self.quote_venue and self.mark is not None:
                self.last_fills.extend(self.exchange.on_trade(t, self.mark))
        self.last_fills = self.last_fills[-20:]
        self.exchange.advance(now)

        bid, ask = book.best_bid(), book.best_ask()
        if cons is None or cons.crossed or bid is None or ask is None or book.is_crossed:
            # stale / inconsistent data: stand down rather than quote blind
            if self.quote is not None:
                self.exchange.submit(None, now)
                self.quote = None
            return

        self.fair = cons.mid
        self.mark = (float(bid.price) + float(ask.price)) / 2
        self.vol.update(now, cons.mid)
        self.stats.update(now, self.exchange.equity(self.mark), self.exchange.position)
        if now - self._last_quote_ts >= self.requote_s:
            q = compute_quote(self.params, cons.mid, self.exchange.position, self.vol.sigma_bps)
            # post-only: never quote through the venue's own opposite touch
            tick = self.params.tick
            if q.bid is not None:
                q = replace(q, bid=min(q.bid, float(ask.price) - tick))
            if q.ask is not None:
                q = replace(q, ask=max(q.ask, float(bid.price) + tick))
            self.quote = q
            self.exchange.submit(q, now)
            self._last_quote_ts = now

    def summary(self) -> dict[str, float]:
        return summarize(self.exchange, self.stats, self.mark or 0.0)


@dataclass
class ArbStats:
    episodes_gross: int = 0  # consolidated BBO crossed
    episodes_net: int = 0  # ... and still positive after taker fees
    best_net_bps: float = float("-inf")
    last: ArbSignal | None = None
    _active_gross: bool = field(default=False, repr=False)
    _active_net: bool = field(default=False, repr=False)

    def update(self, sig: ArbSignal | None) -> None:
        gross = sig is not None
        net = sig is not None and sig.profitable
        self.episodes_gross += gross and not self._active_gross
        self.episodes_net += net and not self._active_net
        self._active_gross, self._active_net = gross, net
        if sig is not None:
            self.last = sig
            self.best_net_bps = max(self.best_net_bps, sig.net_bps)


class Pipeline:
    """Single entry point for raw venue messages, shared by live, record and backtest.

    ``process`` is synchronous and clock-free (time is an argument), which is
    what makes a recorded session replay to exactly the same book states and
    paper-trading result as the live run that produced it.
    """

    def __init__(
        self,
        market: Market,
        mm: MarketMaker | None = None,
        recorder: Recorder | None = None,
        max_age_s: float = 5.0,
    ) -> None:
        self.market = market
        self.mm = mm
        self.recorder = recorder
        self.max_age_s = max_age_s
        self.cons: Consolidated | None = None
        self.arb = ArbStats()
        self.updates = 0

    def process(self, venue: str, raw: str | bytes, ts: float, kind: str = "ws") -> IngestResult:
        if self.recorder is not None:
            self.recorder.write(ts, venue, kind, raw)
        res = self.market.ingest(venue, raw, ts, kind)
        if res.book_changed or res.trades:
            self.updates += 1
            self._refresh(ts, res.trades)
        return res

    def tick(self, now: float) -> None:
        """Timer-driven refresh so staleness is noticed even when feeds go silent."""
        self._refresh(now, [])

    def _refresh(self, now: float, trades: list[Trade]) -> None:
        self.cons = consolidate(self.market, now, self.max_age_s)
        self.arb.update(self.cons.arb if self.cons else None)
        if self.mm is not None:
            self.mm.step(now, self.cons, trades, self.market.venues[self.mm.quote_venue].sync.book)

    @property
    def venue_states(self) -> list[VenueState]:
        return list(self.market.venues.values())
