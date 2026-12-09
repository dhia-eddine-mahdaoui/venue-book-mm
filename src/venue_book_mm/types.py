from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, NamedTuple

Aggressor = Literal["buy", "sell"]


class Level(NamedTuple):
    price: Decimal
    qty: Decimal


@dataclass(frozen=True, slots=True)
class Trade:
    """A public trade print. ``aggressor`` is the side of the taker."""

    venue: str
    ts: float
    price: float
    qty: float
    aggressor: Aggressor


class ResyncRequired(Exception):
    """Raised by a venue synchroniser when the local book can no longer be trusted.

    The synchroniser has already reset itself; the caller only needs to
    re-acquire a snapshot (or reconnect) to recover.
    """
