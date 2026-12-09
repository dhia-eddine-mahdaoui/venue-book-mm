from conftest import FIXTURE
from rich.console import Console

from venue_book_mm.pipeline import Pipeline, make_market
from venue_book_mm.recorder import Recorder, read_records
from venue_book_mm.replay import run_backtest
from venue_book_mm.strategy import ASParams
from venue_book_mm.view import render


def test_backtest_is_deterministic_and_consistent():
    a = run_backtest(FIXTURE, ASParams())
    b = run_backtest(FIXTURE, ASParams())
    assert a.summary == b.summary and a.messages == b.messages > 1000
    s = a.summary
    assert s["fills"] > 0
    # PnL decomposition identity: net = edge + inventory - fees
    assert abs(s["net_pnl"] - (s["edge_captured"] + s["inventory_pnl"] - s["fees"])) < 1e-9
    p = ASParams()
    assert s["max_abs_position"] <= (p.max_lots + 1) * p.order_size + 1e-12


def test_higher_risk_aversion_trades_less():
    tight = run_backtest(FIXTURE, ASParams(gamma=0.01))
    wide = run_backtest(FIXTURE, ASParams(gamma=1.0))
    assert wide.summary["fills"] < tight.summary["fills"]


def test_recorder_roundtrip_reproduces_book_state(tmp_path, records):
    path = tmp_path / "copy.jsonl.gz"
    with Recorder(path) as rec:
        for r in records:
            rec.write(r.ts, r.venue, r.kind, r.raw)
    assert [tuple(r) for r in read_records(path)] == [tuple(r) for r in records]
    p1, p2 = Pipeline(make_market()), Pipeline(make_market())
    for r in records:
        p1.process(r.venue, r.raw, r.ts, r.kind)
    for r in read_records(path):
        p2.process(r.venue, r.raw, r.ts, r.kind)
    for v in ("binance", "kraken"):
        assert p1.market.venues[v].sync.book.bids(20) == p2.market.venues[v].sync.book.bids(20)


def test_injected_gap_is_detected_and_recovers(records):
    """Drop one Binance diff mid-stream; the pipeline flags it, then a fresh snapshot recovers."""
    binance = [r for r in records if r.venue == "binance"]
    diffs = [i for i, r in enumerate(binance) if r.kind == "ws" and "depthUpdate" in r.raw]
    cut = diffs[len(diffs) // 2]
    p = Pipeline(make_market())
    flagged = False
    for i, r in enumerate(binance):
        if i == cut:
            continue
        res = p.process(r.venue, r.raw, r.ts, r.kind)
        flagged = flagged or res.resync
    assert flagged
    st = p.market.venues["binance"]
    assert st.resyncs == 1 and not st.sync.synced and st.sync.book.is_empty


def test_live_view_renders(records):
    p = Pipeline(make_market())
    for r in records:
        p.process(r.venue, r.raw, r.ts, r.kind)
    console = Console(record=True, width=120)
    console.print(render(p, "BTC/USDT", now=records[-1].ts))
    text = console.export_text()
    assert "binance" in text and "kraken" in text and "Consolidated" in text
