from __future__ import annotations

from dataclasses import dataclass

from venue_book_mm.market import Market


@dataclass(frozen=True, slots=True)
class TopLevel:
    venue: str
    price: float
    qty: float


@dataclass(frozen=True, slots=True)
class ArbSignal:
    """Buy at ``buy_venue``'s ask, sell at ``sell_venue``'s bid."""

    buy_venue: str
    sell_venue: str
    buy_px: float
    sell_px: float
    size: float  # limited by the smaller top-of-book quantity
    gross_bps: float
    net_bps: float  # after both venues' taker fees

    @property
    def profitable(self) -> bool:
        return self.net_bps > 0


@dataclass(frozen=True, slots=True)
class Consolidated:
    bid: TopLevel
    ask: TopLevel
    venues: tuple[str, ...]
    arb: ArbSignal | None

    @property
    def mid(self) -> float:
        return (self.bid.price + self.ask.price) / 2

    @property
    def spread(self) -> float:
        return self.ask.price - self.bid.price

    @property
    def spread_bps(self) -> float:
        return self.spread / self.mid * 1e4

    @property
    def crossed(self) -> bool:
        return self.bid.price >= self.ask.price


def consolidate(market: Market, now: float, max_age_s: float = 5.0) -> Consolidated | None:
    """Best bid / offer across venues whose books are synced, live and sane.

    A venue is excluded when it is not synced, has been silent for ``max_age_s``,
    is empty on a side, or has a locally crossed book. Returns ``None`` if fewer
    than one venue qualifies. When the consolidated BBO is itself crossed that
    *is* the arbitrage signal; fees decide whether it is actionable.
    """
    tops: dict[str, tuple[TopLevel, TopLevel]] = {}
    for name, st in market.venues.items():
        book = st.sync.book
        if not st.sync.synced or now - st.last_msg_ts > max_age_s or book.is_crossed:
            continue
        b, a = book.best_bid(), book.best_ask()
        if b is None or a is None:
            continue
        tops[name] = (TopLevel(name, float(b.price), float(b.qty)), TopLevel(name, float(a.price), float(a.qty)))
    if not tops:
        return None

    best_bid = max((t[0] for t in tops.values()), key=lambda t: t.price)
    best_ask = min((t[1] for t in tops.values()), key=lambda t: t.price)

    arb: ArbSignal | None = None
    for buy_v, (_, ask) in tops.items():
        for sell_v, (bid, _) in tops.items():
            if buy_v == sell_v:
                continue
            gross = (bid.price - ask.price) / ask.price * 1e4
            if gross <= 0:
                continue
            fees = market.venues[buy_v].taker_bps + market.venues[sell_v].taker_bps
            sig = ArbSignal(buy_v, sell_v, ask.price, bid.price, min(ask.qty, bid.qty), gross, gross - fees)
            if arb is None or sig.net_bps > arb.net_bps:
                arb = sig
    return Consolidated(best_bid, best_ask, tuple(tops), arb)
