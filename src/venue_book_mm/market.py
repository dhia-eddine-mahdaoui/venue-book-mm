from __future__ import annotations

from dataclasses import dataclass, field

from venue_book_mm.types import ResyncRequired, Trade
from venue_book_mm.venues.base import BookSync, parse_json


@dataclass
class VenueState:
    name: str
    sync: BookSync
    taker_bps: float
    connected: bool = False
    msgs: int = 0
    resyncs: int = 0
    errors: int = 0
    last_msg_ts: float = 0.0
    last_reason: str = ""


@dataclass
class IngestResult:
    book_changed: bool = False
    trades: list[Trade] = field(default_factory=list)
    resync: bool = False


class Market:
    """Owns one synchroniser per venue and routes raw messages to it."""

    def __init__(self, syncs: dict[str, BookSync], taker_bps: dict[str, float] | None = None) -> None:
        taker_bps = taker_bps or {}
        self.venues = {n: VenueState(n, s, taker_bps.get(n, 1.0)) for n, s in syncs.items()}

    def ingest(self, venue: str, raw: str | bytes, ts: float, kind: str = "ws") -> IngestResult:
        st = self.venues[venue]
        st.msgs += 1
        st.last_msg_ts = ts
        try:
            msg = parse_json(raw)
        except ValueError:
            st.errors += 1
            return IngestResult()
        if not isinstance(msg, dict):
            return IngestResult()
        before = st.sync.updates
        try:
            if kind == "snapshot":
                st.sync.on_snapshot(msg)
                trades: list[Trade] = []
            else:
                trades = st.sync.on_message(msg, ts)
        except ResyncRequired as exc:
            st.resyncs += 1
            st.last_reason = str(exc)
            return IngestResult(resync=True)
        return IngestResult(st.sync.updates != before, trades)
