from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ASParams:
    """Avellaneda-Stoikov parameters.

    Prices are handled in basis points of the fair price and inventory in
    "lots" (multiples of ``order_size``), which keeps ``gamma`` and ``k``
    portable across instruments:

    * ``gamma``  - risk aversion, 1 / (bps * lot)
    * ``k``      - order-arrival decay, 1 / bps (larger -> fills fall off faster with distance)
    * ``horizon_s`` - the (T - t) term. A constant is the usual infinite-horizon
      simplification; the quotes then depend on inventory and volatility only.
    """

    gamma: float = 0.1
    k: float = 1.5
    horizon_s: float = 60.0
    order_size: float = 0.001
    max_lots: float = 5.0
    tick: float = 0.01
    min_half_spread_bps: float = 0.5  # floor, should cover the maker fee


@dataclass(frozen=True, slots=True)
class Quote:
    bid: float | None
    ask: float | None
    size: float
    reservation: float
    spread_bps: float


class VolEstimator:
    """EWMA of squared log-returns per second, sampled on a fixed grid.

    Sampling at ~1s avoids the bid/ask-bounce noise that dominates tick-level
    returns. Output is sigma in bps / sqrt(second).
    """

    def __init__(self, halflife_s: float = 30.0, sample_s: float = 1.0, floor_bps: float = 0.2, warmup: int = 10) -> None:
        self.halflife_s = halflife_s
        self.sample_s = sample_s
        self.floor_bps = floor_bps
        self.warmup = warmup
        self._last_ts: float | None = None
        self._last_mid = 0.0
        self._var = 0.0  # (bps^2) / s
        self._n = 0

    def update(self, ts: float, mid: float) -> None:
        if self._last_ts is None:
            self._last_ts, self._last_mid = ts, mid
            return
        dt = ts - self._last_ts
        if dt < self.sample_s:
            return
        r_bps = math.log(mid / self._last_mid) * 1e4
        w = 1.0 - 0.5 ** (dt / self.halflife_s)
        inst = r_bps * r_bps / dt
        self._var = inst if self._n == 0 else (1 - w) * self._var + w * inst
        self._n += 1
        self._last_ts, self._last_mid = ts, mid

    @property
    def sigma_bps(self) -> float:
        if self._n < self.warmup:
            return self.floor_bps
        return max(math.sqrt(self._var), self.floor_bps)


def compute_quote(p: ASParams, fair: float, position: float, sigma_bps: float) -> Quote:
    """Avellaneda-Stoikov quotes around the reservation price.

    reservation:  r = s * (1 - q * gamma * sigma^2 * tau)          (long -> shift down)
    spread:       d = gamma * sigma^2 * tau + (2/gamma) * ln(1 + gamma/k)
    quotes:       r -/+ max(d/2, floor), snapped to the tick grid away from fair
    Sides are withdrawn once |inventory| reaches ``max_lots`` on that side.
    """
    q = position / p.order_size
    risk = p.gamma * sigma_bps**2 * p.horizon_s  # bps^2-weighted risk term (bps per lot)
    shift_bps = q * risk
    reservation = fair * (1.0 - shift_bps / 1e4)
    spread_bps = risk + (2.0 / p.gamma) * math.log(1.0 + p.gamma / p.k)
    half = max(spread_bps / 2.0, p.min_half_spread_bps) * fair / 1e4

    bid: float | None = math.floor((reservation - half) / p.tick) * p.tick
    ask: float | None = math.ceil((reservation + half) / p.tick) * p.tick
    if q >= p.max_lots:
        bid = None
    if q <= -p.max_lots:
        ask = None
    return Quote(bid, ask, p.order_size, reservation, spread_bps)
