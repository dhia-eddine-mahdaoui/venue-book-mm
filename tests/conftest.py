from __future__ import annotations

from pathlib import Path

import pytest

from venue_book_mm.recorder import Record, read_records

FIXTURE = Path(__file__).parent / "fixtures" / "session.jsonl.gz"


@pytest.fixture(scope="session")
def records() -> list[Record]:
    """A real 25 s recording of Binance + Kraken BTC/USDT (no network needed)."""
    return list(read_records(FIXTURE))
