from __future__ import annotations

from typing import Any

from venue_book_mm.book import ASK, BID, OrderBook
from venue_book_mm.types import ResyncRequired, Trade
from venue_book_mm.venues.base import dec

WS_URL = "wss://stream.binance.com:9443"
REST_URL = "https://api.binance.com"


def stream_symbol(symbol: str) -> str:
    """'BTC/USDT' -> 'btcusdt'"""
    return symbol.replace("/", "").lower()


class BinanceSync:
    """Implements Binance's documented local-book procedure.

    1. Buffer diff events while no snapshot is held.
    2. On snapshot (``lastUpdateId = L``): drop events with ``u <= L``; the first
       remaining event must satisfy ``U <= L+1 <= u``; otherwise the snapshot is
       older than the stream and must be refetched.
    3. Afterwards every event must satisfy ``U == prev_u + 1``; a gap means lost
       data, so the book is discarded and a new snapshot is required.
    """

    venue = "binance"

    def __init__(self, max_buffer: int = 5000) -> None:
        self.book = OrderBook()
        self.updates = 0
        self._max_buffer = max_buffer
        self._buffer: list[dict[str, Any]] = []
        self._last_u: int | None = None
        self._first = True

    @property
    def synced(self) -> bool:
        return self._last_u is not None

    def reset(self) -> None:
        self.book.clear()
        self._buffer.clear()
        self._last_u = None
        self._first = True
        self.updates += 1

    def _fail(self, reason: str) -> ResyncRequired:
        self.reset()
        return ResyncRequired(reason)

    def on_snapshot(self, msg: dict[str, Any]) -> None:
        last_id = int(msg["lastUpdateId"])
        self.book.load(
            ((dec(p), dec(q)) for p, q in msg["bids"]),
            ((dec(p), dec(q)) for p, q in msg["asks"]),
        )
        self._last_u = last_id
        self._first = True
        self.updates += 1
        pending, self._buffer = self._buffer, []
        for ev in pending:
            self._apply(ev)

    def on_message(self, msg: dict[str, Any], ts: float) -> list[Trade]:
        msg = msg.get("data", msg)  # combined-stream envelope
        kind = msg.get("e")
        if kind == "depthUpdate":
            if self._last_u is None:
                if len(self._buffer) >= self._max_buffer:
                    raise self._fail("event buffer overflow while waiting for snapshot")
                self._buffer.append(msg)
            else:
                self._apply(msg)
            return []
        if kind == "trade":
            # "m": buyer is the maker -> the aggressor sold
            return [Trade(self.venue, ts, float(msg["p"]), float(msg["q"]), "sell" if msg["m"] else "buy")]
        return []

    def _apply(self, ev: dict[str, Any]) -> None:
        assert self._last_u is not None
        first_id, final_id = int(ev["U"]), int(ev["u"])
        if self._first:
            if final_id <= self._last_u:
                return  # already contained in the snapshot
            if not first_id <= self._last_u + 1 <= final_id:
                raise self._fail(
                    f"snapshot {self._last_u} not stitchable with event [{first_id},{final_id}]"
                )
            self._first = False
        elif first_id != self._last_u + 1:
            raise self._fail(f"sequence gap: expected U={self._last_u + 1}, got {first_id}")
        for p, q in ev["b"]:
            self.book.set_level(BID, dec(p), dec(q))
        for p, q in ev["a"]:
            self.book.set_level(ASK, dec(p), dec(q))
        self._last_u = final_id
        self.updates += 1
