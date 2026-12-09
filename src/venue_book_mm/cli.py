from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.live import Live
from rich.table import Table

from venue_book_mm.feeds import run_feeds
from venue_book_mm.pipeline import MarketMaker, Pipeline, make_market
from venue_book_mm.recorder import Recorder
from venue_book_mm.replay import BacktestResult, run_backtest
from venue_book_mm.sim import PaperExchange
from venue_book_mm.strategy import ASParams
from venue_book_mm.view import render


def _add_strategy_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("strategy / simulator")
    g.add_argument("--gamma", default="0.1", help="risk aversion (backtest accepts a comma list to sweep)")
    g.add_argument("--k", type=float, default=1.5, help="order-arrival decay, 1/bps")
    g.add_argument("--horizon", type=float, default=60.0, help="A-S (T-t) in seconds")
    g.add_argument("--size", type=float, default=0.001, help="quote size in base currency")
    g.add_argument("--max-lots", type=float, default=5.0, help="stop quoting a side at this many lots of inventory")
    g.add_argument("--tick", type=float, default=0.01, help="quote price tick")
    g.add_argument("--min-half-spread-bps", type=float, default=0.5)
    g.add_argument("--maker-bps", type=float, default=0.5, help="simulated maker fee")
    g.add_argument("--latency-ms", type=float, default=50.0, help="simulated order latency")
    g.add_argument("--optimistic", action="store_true", help="fill when the tape touches (not only trades through) our price")


def _params(args: argparse.Namespace, gamma: float) -> ASParams:
    return ASParams(
        gamma=gamma, k=args.k, horizon_s=args.horizon, order_size=args.size, max_lots=args.max_lots,
        tick=args.tick, min_half_spread_bps=args.min_half_spread_bps,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vbm", description="Multi-venue L2 books + Avellaneda-Stoikov paper market maker")
    sub = p.add_subparsers(dest="cmd", required=True)

    live = sub.add_parser("live", help="live view: books, consolidated BBO, arb, paper market maker")
    live.add_argument("--symbol", default="BTC/USDT")
    live.add_argument("--duration", type=float, default=0.0, help="stop after N seconds (0 = until Ctrl-C)")
    live.add_argument("--no-mm", action="store_true", help="market data only")
    live.add_argument("--record", metavar="FILE", help="also record raw messages (.jsonl or .jsonl.gz)")
    live.add_argument("--plain", action="store_true", help="print one log line per second instead of the rich UI")
    live.add_argument("--taker-bps", type=float, default=1.0, help="assumed taker fee on both venues (arb net-of-fees)")
    _add_strategy_args(live)

    rec = sub.add_parser("record", help="record raw venue messages for later replay")
    rec.add_argument("-o", "--output", required=True)
    rec.add_argument("--symbol", default="BTC/USDT")
    rec.add_argument("--duration", type=float, default=60.0)

    bt = sub.add_parser("backtest", help="replay a recording through the same pipeline")
    bt.add_argument("file")
    bt.add_argument("--taker-bps", type=float, default=1.0)
    _add_strategy_args(bt)
    return p


async def _run_live(args: argparse.Namespace, console: Console, with_view: bool) -> Pipeline:
    market = make_market({"binance": args.taker_bps, "kraken": args.taker_bps})
    recorder = Recorder(args.record) if args.record else None
    mm = None
    if not args.no_mm:
        mm = MarketMaker(
            _params(args, float(args.gamma)),
            PaperExchange(args.maker_bps, args.latency_ms / 1000.0, args.optimistic),
        )
    pipe = Pipeline(market, mm, recorder)
    stop = asyncio.Event()
    tasks = await run_feeds(pipe, args.symbol, stop)
    deadline = time.time() + args.duration if args.duration > 0 else None
    try:
        if args.cmd == "live" and with_view:
            with Live(render(pipe, args.symbol), console=console, refresh_per_second=4, screen=False) as live:
                while deadline is None or time.time() < deadline:
                    await asyncio.sleep(0.25)
                    live.update(render(pipe, args.symbol))
        else:
            last = 0.0
            while deadline is None or time.time() < deadline:
                await asyncio.sleep(0.25)
                if time.time() - last >= (5.0 if args.cmd == "record" else 1.0):
                    last = time.time()
                    console.print(_status_line(pipe, args.cmd))
    finally:
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        if recorder is not None:
            recorder.close()
    return pipe


def _status_line(pipe: Pipeline, cmd: str) -> str:
    parts = [f"{s.name}:{'sync' if s.sync.synced else 'down'}/{s.msgs}msg/{s.resyncs}resync" for s in pipe.venue_states]
    c = pipe.cons
    if c is not None:
        parts.append(f"bid {c.bid.price:.2f}[{c.bid.venue}] ask {c.ask.price:.2f}[{c.ask.venue}] spr {c.spread_bps:.2f}bps")
        if c.arb:
            parts.append(f"ARB net {c.arb.net_bps:+.2f}bps")
    if pipe.mm is not None:
        s = pipe.mm.summary()
        parts.append(f"pos {s['position']:+.4f} pnl {s['net_pnl']:+.4f} fills {int(s['fills'])}")
    if pipe.recorder is not None:
        parts.append(f"rec {pipe.recorder.count}")
    return "  ".join(parts)


def _print_backtest(console: Console, results: list[tuple[float, BacktestResult]]) -> None:
    r0 = results[0][1]
    console.print(
        f"{r0.messages:,} messages over {r0.end_ts - r0.start_ts:.1f}s; resyncs {r0.resyncs}; "
        f"arb episodes: crossed {r0.arb.episodes_gross}, net-of-fees {r0.arb.episodes_net}"
    )
    t = Table(title="Backtest (one column per gamma)")
    t.add_column("metric")
    for gamma, _ in results:
        t.add_column(f"gamma={gamma:g}", justify="right")
    rows = [
        ("net PnL", "net_pnl", "{:+.4f}"), ("edge captured", "edge_captured", "{:+.4f}"),
        ("inventory PnL", "inventory_pnl", "{:+.4f}"), ("fees", "fees", "{:.4f}"),
        ("fills", "fills", "{:.0f}"), ("volume", "volume", "{:,.1f}"), ("end position", "position", "{:+.4f}"),
        ("max |position|", "max_abs_position", "{:.4f}"), ("avg |position|", "avg_abs_position", "{:.5f}"),
        ("max drawdown", "max_drawdown", "{:.4f}"),
    ]
    for label, key, fmt in rows:
        t.add_row(label, *(fmt.format(r.summary[key]) for _, r in results))
    console.print(t)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")

    if args.cmd == "backtest":
        path = Path(args.file)
        if not path.exists():
            console.print(f"[red]no such file: {path}[/red]")
            return 2
        taker = {"binance": args.taker_bps, "kraken": args.taker_bps}
        results = [
            (g, run_backtest(path, _params(args, g), args.maker_bps, args.latency_ms / 1000.0, args.optimistic, taker))
            for g in (float(x) for x in str(args.gamma).split(","))
        ]
        _print_backtest(console, results)
        return 0

    try:
        if args.cmd == "record":
            args.no_mm, args.record, args.taker_bps = True, args.output, 1.0
            pipe = asyncio.run(_run_live(args, console, with_view=False))
            console.print(f"recorded {pipe.recorder.count if pipe.recorder else 0} messages -> {args.output}")
        else:
            with_view = not args.plain and sys.stdout.isatty()
            pipe = asyncio.run(_run_live(args, console, with_view))
            if pipe.mm is not None:
                s = pipe.mm.summary()
                console.print(f"final: net PnL {s['net_pnl']:+.4f}, fills {int(s['fills'])}, position {s['position']:+.5f}")
    except KeyboardInterrupt:
        console.print("stopped")
    return 0
