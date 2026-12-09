from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from venue_book_mm.pipeline import ArbStats, MarketMaker, Pipeline, make_market
from venue_book_mm.recorder import read_records
from venue_book_mm.sim import PaperExchange
from venue_book_mm.strategy import ASParams


@dataclass
class BacktestResult:
    summary: dict[str, float]
    arb: ArbStats
    resyncs: dict[str, int]
    messages: int
    start_ts: float
    end_ts: float


def run_backtest(
    path: str | Path,
    params: ASParams,
    maker_fee_bps: float = 0.5,
    latency_s: float = 0.05,
    optimistic: bool = False,
    taker_bps: dict[str, float] | None = None,
) -> BacktestResult:
    """Replay a recording through the exact live code path with simulated time."""
    mm = MarketMaker(params, PaperExchange(maker_fee_bps, latency_s, optimistic))
    pipe = Pipeline(make_market(taker_bps), mm)
    first = last = 0.0
    n = 0
    for rec in read_records(path):
        if n == 0:
            first = rec.ts
        pipe.process(rec.venue, rec.raw, rec.ts, rec.kind)
        last = rec.ts
        n += 1
    return BacktestResult(
        mm.summary(),
        pipe.arb,
        {s.name: s.resyncs for s in pipe.venue_states},
        n,
        first,
        last,
    )
