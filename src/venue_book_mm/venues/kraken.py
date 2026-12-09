from __future__ import annotations

import zlib
from decimal import Decimal
from typing import Any

from venue_book_mm.book import ASK, BID, OrderBook
from venue_book_mm.types import ResyncRequired, Trade
from venue_book_mm.venues.base import dec

WS_URL = "wss://ws.kraken.com/v2"
CHECKSUM_LEVELS = 10


def _fmt(x: Decimal) -> str:
    """Kraken checksum field: drop the decimal point, then strip leading zeros."""
    return format(x, "f").replace(".", "").lstrip("0")


def book_checksum(book: OrderBook) -> int:
    """CRC32 over the top 10 asks (ascending) then the top 10 bids (descending)."""
    parts = [_fmt(lv.price) + _fmt(lv.qty) for lv in book.asks(CHECKSUM_LEVELS)]
    parts += [_fmt(lv.price) + _fmt(lv.qty) for lv in book.bids(CHECKSUM_LEVELS)]
    return zlib.crc32("".join(parts).encode()) & 0xFFFFFFFF


def subscribe_messages(symbol: str, depth: int) -> list[dict[str, Any]]:
    return [
        {"method": "subscribe", "params": {"channel": "book", "symbol": [symbol], "depth": depth}},
        {"method": "subscribe", "params": {"channel": "trade", "symbol": [symbol], "snapshot": False}},
    ]


class KrakenSync:
    """Kraken v2 book channel: snapshot + incremental updates, no sequence numbers.

    Integrity is guaranteed by the per-message CRC32 checksum instead; the book
    is truncated to the subscribed depth after every update (as the venue does)
    so the checksum is comparable. Any mismatch discards the book.
    """

    venue = "kraken"

    def __init__(self, depth: int = 25) -> None:
        self.depth = depth
        self.book = OrderBook()
        self.updates = 0
        self._synced = False

    @property
    def synced(self) -> bool:
        return self._synced

    def reset(self) -> None:
        self.book.clear()
        self._synced = False
        self.updates += 1

    def on_snapshot(self, msg: dict[str, Any]) -> None:  # pragma: no cover - not used by Kraken
        raise NotImplementedError("Kraken delivers its snapshot over the websocket")

    def on_message(self, msg: dict[str, Any], ts: float) -> list[Trade]:
        channel = msg.get("channel")
        if channel == "book" and msg.get("type") in ("snapshot", "update"):
            for item in msg["data"]:
                self._on_book(msg["type"], item)
        elif channel == "trade" and msg.get("type") == "update":
            return [
                Trade(self.venue, ts, float(t["price"]), float(t["qty"]), t["side"])
                for t in msg["data"]
            ]
        return []

    def _on_book(self, kind: str, item: dict[str, Any]) -> None:
        if kind == "snapshot":
            self.book.clear()
        elif not self._synced:
            return  # update for a book we have already discarded: wait for the next snapshot
        for lv in item.get("bids", ()):
            self.book.set_level(BID, dec(lv["price"]), dec(lv["qty"]))
        for lv in item.get("asks", ()):
            self.book.set_level(ASK, dec(lv["price"]), dec(lv["qty"]))
        self.book.truncate(self.depth)
        self.updates += 1
        self._synced = True
        expected = item.get("checksum")
        if expected is not None and book_checksum(self.book) != int(expected):
            self.reset()
            raise ResyncRequired("checksum mismatch")
