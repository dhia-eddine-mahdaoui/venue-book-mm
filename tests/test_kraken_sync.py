import pytest

from venue_book_mm.types import ResyncRequired
from venue_book_mm.venues import KrakenSync
from venue_book_mm.venues.base import parse_json
from venue_book_mm.venues.kraken import book_checksum


def kraken_book_msgs(records):
    msgs = (parse_json(r.raw) for r in records if r.venue == "kraken")
    return [m for m in msgs if m.get("channel") == "book"]


def test_every_recorded_checksum_matches(records):
    """Venue-provided CRC32 on every update of a real session == our local book."""
    s = KrakenSync(depth=25)
    checked = 0
    for r in (r for r in records if r.venue == "kraken"):
        msg = parse_json(r.raw)
        s.on_message(msg, r.ts)  # raises ResyncRequired on any mismatch
        if msg.get("channel") == "book":
            checked += len(msg["data"])
    assert checked > 100 and s.synced and not s.book.is_crossed


def test_corrupted_checksum_triggers_resync(records):
    s = KrakenSync(depth=25)
    msgs = kraken_book_msgs(records)
    s.on_message(msgs[0], 0)
    bad = msgs[1]
    bad["data"][0]["checksum"] = (bad["data"][0]["checksum"] + 1) % 2**32
    with pytest.raises(ResyncRequired):
        s.on_message(bad, 0)
    assert not s.synced and s.book.is_empty


def test_updates_ignored_until_new_snapshot(records):
    s = KrakenSync(depth=25)
    msgs = kraken_book_msgs(records)
    s.on_message(msgs[1], 0)  # an update with no snapshot: ignored
    assert not s.synced and s.book.is_empty
    s.on_message(msgs[0], 0)
    assert s.synced


def test_book_truncated_to_subscribed_depth(records):
    s = KrakenSync(depth=25)
    for r in (r for r in records if r.venue == "kraken"):
        s.on_message(parse_json(r.raw), r.ts)
        assert len(s.book.bids()) <= 25 and len(s.book.asks()) <= 25
    assert book_checksum(s.book) > 0
