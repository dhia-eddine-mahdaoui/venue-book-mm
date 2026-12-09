from __future__ import annotations

from dataclasses import dataclass, field

from venue_book_mm.strategy import Quote
from venue_book_mm.types import Trade


@dataclass(slots=True)
class Order:
    side: str  # "buy" | "sell"
    price: float
    qty: float


@dataclass(frozen=True, slots=True)
class Fill:
    ts: float
    side: str
    price: float
    qty: float
    fee: float
    fair: float  # fair price when the fill happened, for edge accounting

    @property
    def edge(self) -> float:
        """Quote currency captured versus fair (positive = we were paid to trade)."""
        sign = 1.0 if self.side == "buy" else -1.0
        return sign * (self.fair - self.price) * self.qty


class PaperExchange:
    """Single-instrument paper venue driven by the real public trade tape.

    Fill model (deliberately conservative, no queue-position magic):

    * An order becomes live ``latency_s`` after submission; a cancel/replace is
      also delayed, so the old quote can still be picked off meanwhile.
    * A resting bid is filled by a *sell-aggressor* print at a price strictly
      below it (``<=`` with ``optimistic=True``), and an ask by a buy-aggressor
      print strictly above. Fill size is capped by the print size, so partial
      fills happen, and fills execute at our limit price.
    * Maker fee is charged on notional.
    """

    def __init__(self, maker_fee_bps: float = 0.5, latency_s: float = 0.05, optimistic: bool = False) -> None:
        self.maker_fee_bps = maker_fee_bps
        self.latency_s = latency_s
        self.optimistic = optimistic
        self.cash = 0.0
        self.position = 0.0
        self.fees = 0.0
        self.volume = 0.0
        self.fills: list[Fill] = []
        self.live: dict[str, Order | None] = {"buy": None, "sell": None}
        self._pending: dict[str, tuple[float, Order | None]] = {}

    def submit(self, quote: Quote | None, now: float) -> None:
        """Replace both sides (``None`` / missing side = cancel)."""
        live_at = now + self.latency_s
        bid = Order("buy", quote.bid, quote.size) if quote and quote.bid is not None else None
        ask = Order("sell", quote.ask, quote.size) if quote and quote.ask is not None else None
        self._pending["buy"] = (live_at, bid)
        self._pending["sell"] = (live_at, ask)

    def advance(self, now: float) -> None:
        for side in list(self._pending):
            live_at, order = self._pending[side]
            if live_at <= now:
                self.live[side] = order
                del self._pending[side]

    def on_trade(self, trade: Trade, fair: float) -> list[Fill]:
        self.advance(trade.ts)
        out: list[Fill] = []
        if trade.aggressor == "sell":
            order = self.live["buy"]
            hit = order is not None and (trade.price <= order.price if self.optimistic else trade.price < order.price)
        else:
            order = self.live["sell"]
            hit = order is not None and (trade.price >= order.price if self.optimistic else trade.price > order.price)
        if order is not None and hit:
            qty = min(order.qty, trade.qty)
            out.append(self._fill(trade.ts, order, qty, fair))
            order.qty -= qty
            if order.qty <= 1e-12:
                self.live[order.side] = None
        return out

    def _fill(self, ts: float, order: Order, qty: float, fair: float) -> Fill:
        notional = order.price * qty
        fee = notional * self.maker_fee_bps / 1e4
        if order.side == "buy":
            self.cash -= notional
            self.position += qty
        else:
            self.cash += notional
            self.position -= qty
        self.cash -= fee
        self.fees += fee
        self.volume += notional
        fill = Fill(ts, order.side, order.price, qty, fee, fair)
        self.fills.append(fill)
        return fill

    def equity(self, fair: float) -> float:
        return self.cash + self.position * fair


@dataclass
class StatsTracker:
    """Equity curve + inventory statistics, sampled on a fixed time grid."""

    sample_s: float = 1.0
    _last_ts: float | None = None
    _equity_peak: float = float("-inf")
    max_drawdown: float = 0.0
    max_abs_position: float = 0.0
    _abs_pos_integral: float = 0.0
    _elapsed: float = 0.0
    _last_pos: float = 0.0
    curve: list[tuple[float, float, float]] = field(default_factory=list)  # (ts, equity, position)

    def update(self, ts: float, equity: float, position: float) -> None:
        if self._last_ts is not None:
            dt = ts - self._last_ts
            self._abs_pos_integral += abs(self._last_pos) * dt
            self._elapsed += dt
        self._last_pos = position
        self.max_abs_position = max(self.max_abs_position, abs(position))
        if self._last_ts is not None and ts - self._last_ts < self.sample_s:
            return
        self._last_ts = ts
        self._equity_peak = max(self._equity_peak, equity)
        self.max_drawdown = max(self.max_drawdown, self._equity_peak - equity)
        self.curve.append((ts, equity, position))

    @property
    def avg_abs_position(self) -> float:
        return self._abs_pos_integral / self._elapsed if self._elapsed > 0 else 0.0


def summarize(ex: PaperExchange, stats: StatsTracker, fair: float) -> dict[str, float]:
    net = ex.equity(fair)
    edge = sum(f.edge for f in ex.fills)
    return {
        "net_pnl": net,
        "fees": ex.fees,
        "edge_captured": edge,
        "inventory_pnl": net + ex.fees - edge,  # mark-to-fair on the position we carried
        "fills": float(len(ex.fills)),
        "volume": ex.volume,
        "position": ex.position,
        "max_abs_position": stats.max_abs_position,
        "avg_abs_position": stats.avg_abs_position,
        "max_drawdown": stats.max_drawdown,
        "duration_s": stats._elapsed,
    }
