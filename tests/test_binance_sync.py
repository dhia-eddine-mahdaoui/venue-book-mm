import json
from decimal import Decimal as D

import pytest

from venue_book_mm.types import ResyncRequired
from venue_book_mm.venues import BinanceSync


def diff(first, last, b=(), a=()):
    return {
        "e": "depthUpdate", "U": first, "u": last,
        "b": [[str(p), str(q)] for p, q in b], "a": [[str(p), str(q)] for p, q in a],
    }


SNAP = {"lastUpdateId": 100, "bids": [["99", "1"], ["98", "1"]], "asks": [["101", "1"], ["102", "1"]]}


def test_events_before_snapshot_are_buffered_then_stitched():
    s = BinanceSync()
    s.on_message(diff(95, 99, b=[(99, 7)]), 0)      # entirely before snapshot: dropped
    s.on_message(diff(100, 102, b=[(99, 2)]), 0)    # U <= 101 <= u: first valid event
    s.on_message(diff(103, 103, a=[(101, 0)]), 0)
    assert not s.synced
    s.on_snapshot(SNAP)
    assert s.synced
    assert s.book.best_bid() == (D("99"), D("2"))   # buffered diff applied, stale one dropped
    assert s.book.best_ask().price == D("102")


def test_first_event_not_covering_snapshot_forces_resync():
    s = BinanceSync()
    s.on_message(diff(105, 106), 0)                 # U > lastUpdateId + 1: snapshot too old
    with pytest.raises(ResyncRequired):
        s.on_snapshot(SNAP)
    assert not s.synced and s.book.is_empty


def test_sequence_gap_resets_book():
    s = BinanceSync()
    s.on_snapshot(SNAP)
    s.on_message(diff(101, 101, b=[(99, 3)]), 0)
    s.on_message(diff(102, 103, b=[(98, 0)]), 0)
    assert s.book.best_bid().qty == D("3")
    with pytest.raises(ResyncRequired, match="gap"):
        s.on_message(diff(105, 105), 0)             # 104 was lost
    assert not s.synced and s.book.is_empty


def test_recovery_after_gap_with_fresh_snapshot():
    s = BinanceSync()
    s.on_snapshot(SNAP)
    with pytest.raises(ResyncRequired):
        s.on_message(diff(150, 151), 0)
    s.on_message(diff(200, 201, b=[(99, 9)]), 0)    # buffered while resyncing
    s.on_snapshot({**SNAP, "lastUpdateId": 200})
    assert s.synced and s.book.best_bid().qty == D("9")


def test_snapshot_with_empty_buffer_then_straddling_event():
    s = BinanceSync()
    s.on_snapshot(SNAP)
    s.on_message(diff(99, 101, b=[(99, 4)]), 0)     # straddles lastUpdateId: valid
    assert s.book.best_bid().qty == D("4")


def test_buffer_overflow_while_waiting_for_snapshot():
    s = BinanceSync(max_buffer=3)
    for i in range(3):
        s.on_message(diff(i, i), 0)
    with pytest.raises(ResyncRequired):
        s.on_message(diff(4, 4), 0)


def test_trade_event_maps_aggressor():
    s = BinanceSync()
    t = s.on_message({"stream": "x", "data": {"e": "trade", "p": "100.5", "q": "0.2", "m": True}}, 5.0)
    assert (t[0].price, t[0].qty, t[0].aggressor, t[0].ts) == (100.5, 0.2, "sell", 5.0)


def test_recorded_session_has_no_gaps(records):
    """Real data: the Binance stream stitches to the REST snapshot and never gaps."""
    s = BinanceSync()
    for r in (r for r in records if r.venue == "binance"):
        msg = json.loads(r.raw)
        if r.kind == "snapshot":
            s.on_snapshot(msg)
        else:
            s.on_message(msg, r.ts)
    assert s.synced and not s.book.is_crossed and len(s.book) > 100
