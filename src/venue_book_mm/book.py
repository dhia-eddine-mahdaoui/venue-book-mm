from __future__ import annotations

from bisect import bisect_left, insort
from collections.abc import Iterable
from decimal import Decimal

from venue_book_mm.types import Level

BID = "bid"
ASK = "ask"


class OrderBook:
    """Price-level (L2) book with O(log n) lookup and cheap top-of-book access.

    Prices are kept as ``Decimal`` so that venue checksums (which depend on the
    exact textual representation) and tick arithmetic are exact. Each side is a
    ``dict`` for qty plus a sorted price list; with the few hundred levels a
    venue keeps, ``insort`` beats a tree in practice and keeps the code obvious.
    """

    __slots__ = ("_bids", "_asks", "_bid_px", "_ask_px")

    def __init__(self) -> None:
        self._bids: dict[Decimal, Decimal] = {}
        self._asks: dict[Decimal, Decimal] = {}
        self._bid_px: list[Decimal] = []  # ascending; best bid is last
        self._ask_px: list[Decimal] = []  # ascending; best ask is first

    def clear(self) -> None:
        self._bids.clear()
        self._asks.clear()
        self._bid_px.clear()
        self._ask_px.clear()

    def _side(self, side: str) -> tuple[dict[Decimal, Decimal], list[Decimal]]:
        if side == BID:
            return self._bids, self._bid_px
        if side == ASK:
            return self._asks, self._ask_px
        raise ValueError(f"unknown side {side!r}")

    def set_level(self, side: str, price: Decimal, qty: Decimal) -> None:
        """Set absolute quantity at a price; ``qty <= 0`` deletes the level."""
        levels, prices = self._side(side)
        if qty <= 0:
            if price in levels:
                del levels[price]
                del prices[bisect_left(prices, price)]
            return
        if price not in levels:
            insort(prices, price)
        levels[price] = qty

    def load(self, bids: Iterable[tuple[Decimal, Decimal]], asks: Iterable[tuple[Decimal, Decimal]]) -> None:
        self.clear()
        for p, q in bids:
            self.set_level(BID, p, q)
        for p, q in asks:
            self.set_level(ASK, p, q)

    def best_bid(self) -> Level | None:
        if not self._bid_px:
            return None
        p = self._bid_px[-1]
        return Level(p, self._bids[p])

    def best_ask(self) -> Level | None:
        if not self._ask_px:
            return None
        p = self._ask_px[0]
        return Level(p, self._asks[p])

    def bids(self, n: int | None = None) -> list[Level]:
        """Bids, best (highest) first."""
        px = self._bid_px[::-1] if n is None else self._bid_px[::-1][:n]
        return [Level(p, self._bids[p]) for p in px]

    def asks(self, n: int | None = None) -> list[Level]:
        """Asks, best (lowest) first."""
        px = self._ask_px if n is None else self._ask_px[:n]
        return [Level(p, self._asks[p]) for p in px]

    def truncate(self, depth: int) -> None:
        """Keep only the best ``depth`` levels per side (venues with a depth subscription)."""
        while len(self._bid_px) > depth:
            del self._bids[self._bid_px.pop(0)]
        while len(self._ask_px) > depth:
            del self._asks[self._ask_px.pop()]

    @property
    def is_crossed(self) -> bool:
        b, a = self.best_bid(), self.best_ask()
        return b is not None and a is not None and b.price >= a.price

    @property
    def is_empty(self) -> bool:
        return not self._bid_px and not self._ask_px

    def __len__(self) -> int:
        return len(self._bid_px) + len(self._ask_px)
