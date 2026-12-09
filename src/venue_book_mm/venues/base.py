from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Protocol

from venue_book_mm.book import OrderBook
from venue_book_mm.types import Trade


def parse_json(raw: str | bytes) -> Any:
    """Parse JSON keeping floats as ``Decimal`` so the venue's exact text survives.

    Kraken's checksum is computed over the textual price/qty, so ``0.10000000``
    must not collapse to ``0.1``.
    """
    return json.loads(raw, parse_float=Decimal)


def dec(x: Any) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


class BookSync(Protocol):
    """Venue-specific book synchroniser.

    Pure and synchronous on purpose: no sockets, no clocks. The same object is
    driven by the live feeds, the recorder replay and the unit tests.
    """

    venue: str
    book: OrderBook
    updates: int  # increments whenever the book mutates

    @property
    def synced(self) -> bool: ...

    def reset(self) -> None: ...

    def on_snapshot(self, msg: dict[str, Any]) -> None:
        """Out-of-band snapshot (REST). Raises ResyncRequired if it cannot be stitched."""

    def on_message(self, msg: dict[str, Any], ts: float) -> list[Trade]:
        """One websocket message. Raises ResyncRequired on a gap / checksum failure."""
