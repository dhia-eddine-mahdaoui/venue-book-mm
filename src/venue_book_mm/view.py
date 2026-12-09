from __future__ import annotations

import time

from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from venue_book_mm.pipeline import Pipeline


def _px(x: float | None) -> str:
    return "-" if x is None else f"{x:,.2f}"


def venues_table(pipe: Pipeline, now: float) -> Table:
    t = Table(title="Venues", expand=True, title_justify="left")
    for col in ("venue", "state", "msgs", "resyncs", "age", "bid", "ask", "spread bps", "levels"):
        t.add_column(col, justify="left" if col in ("venue", "state") else "right")
    for st in pipe.venue_states:
        book = st.sync.book
        b, a = book.best_bid(), book.best_ask()
        if st.sync.synced:
            state = Text("synced", style="green")
        elif st.connected:
            state = Text("syncing", style="yellow")
        else:
            state = Text("down", style="red")
        spread = (
            f"{float(a.price - b.price) / float(a.price) * 1e4:.2f}" if a is not None and b is not None else "-"
        )
        age = f"{now - st.last_msg_ts:.1f}s" if st.last_msg_ts else "-"
        t.add_row(
            st.name, state, f"{st.msgs:,}", str(st.resyncs), age,
            _px(float(b.price) if b else None), _px(float(a.price) if a else None), spread, str(len(book)),
        )
    return t


def consolidated_panel(pipe: Pipeline) -> Panel:
    c = pipe.cons
    if c is None:
        return Panel(Text("waiting for synced books...", style="yellow"), title="Consolidated")
    arb = pipe.arb
    lines = Text()
    lines.append(f"best bid {c.bid.price:,.2f} ", style="green").append(f"[{c.bid.venue}] x {c.bid.qty:.4f}\n")
    lines.append(f"best ask {c.ask.price:,.2f} ", style="red").append(f"[{c.ask.venue}] x {c.ask.qty:.4f}\n")
    lines.append(f"mid {c.mid:,.2f}   spread {c.spread:,.2f} ({c.spread_bps:.2f} bps)   venues: {', '.join(c.venues)}\n")
    if c.arb is not None:
        a = c.arb
        style = "bold green" if a.profitable else "yellow"
        lines.append(
            f"ARB buy {a.buy_venue} {a.buy_px:,.2f} / sell {a.sell_venue} {a.sell_px:,.2f}  "
            f"size {a.size:.4f}  gross {a.gross_bps:+.2f} bps  net {a.net_bps:+.2f} bps\n",
            style=style,
        )
    else:
        lines.append("no cross-venue arbitrage\n", style="dim")
    best = f"{arb.best_net_bps:+.2f}" if arb.last else "n/a"
    lines.append(
        f"episodes: crossed {arb.episodes_gross}, net-of-fees {arb.episodes_net}, best net {best} bps", style="dim"
    )
    return Panel(lines, title="Consolidated")


def ladder(pipe: Pipeline, venue: str, depth: int = 6) -> Table:
    book = pipe.market.venues[venue].sync.book
    t = Table(title=venue, expand=True, title_justify="left")
    t.add_column("bid qty", justify="right")
    t.add_column("bid", justify="right", style="green")
    t.add_column("ask", justify="right", style="red")
    t.add_column("ask qty", justify="right")
    bids, asks = book.bids(depth), book.asks(depth)
    for i in range(depth):
        b = bids[i] if i < len(bids) else None
        a = asks[i] if i < len(asks) else None
        t.add_row(
            f"{float(b.qty):.4f}" if b else "", f"{float(b.price):,.2f}" if b else "",
            f"{float(a.price):,.2f}" if a else "", f"{float(a.qty):.4f}" if a else "",
        )
    return t


def mm_panel(pipe: Pipeline) -> Panel | None:
    mm = pipe.mm
    if mm is None:
        return None
    s = mm.summary()
    ex = mm.exchange
    q = mm.quote
    t = Table.grid(padding=(0, 2))
    if q is None:
        quote_txt = "pulled (no valid data)"
    else:
        quote_txt = (
            f"bid {_px(q.bid)}  ask {_px(q.ask)}  "
            f"(spread {q.spread_bps:.2f} bps, sigma {mm.vol.sigma_bps:.2f} bps/sqrt(s))"
        )
    t.add_row("quote", quote_txt)
    t.add_row("position", f"{ex.position:+.5f}  (max {s['max_abs_position']:.5f}, avg|q| {s['avg_abs_position']:.5f})")
    t.add_row("net PnL", Text(f"{s['net_pnl']:+,.4f}", style="green" if s["net_pnl"] >= 0 else "red"))
    t.add_row("  edge / inventory / fees", f"{s['edge_captured']:+.4f} / {s['inventory_pnl']:+.4f} / -{s['fees']:.4f}")
    t.add_row("fills / volume", f"{int(s['fills'])} / {s['volume']:,.2f}   max drawdown {s['max_drawdown']:.4f}")
    recent = Table(show_header=True, expand=True, box=None)
    for col in ("time", "side", "price", "qty", "edge"):
        recent.add_column(col, justify="right")
    for f in reversed(mm.last_fills[-5:]):
        recent.add_row(time.strftime("%H:%M:%S", time.localtime(f.ts)), f.side, f"{f.price:,.2f}", f"{f.qty:.5f}", f"{f.edge:+.4f}")
    return Panel(Group(t, recent), title="Avellaneda-Stoikov paper market maker")


def render(pipe: Pipeline, symbol: str, now: float | None = None) -> RenderableType:
    now = now or time.time()
    ladders = Table.grid(expand=True)
    names = [s.name for s in pipe.venue_states]
    for _ in names:
        ladders.add_column(ratio=1)
    ladders.add_row(*(ladder(pipe, n) for n in names))
    parts: list[RenderableType] = [
        Text(f" {symbol}  -  live multi-venue view (Ctrl-C to quit)", style="bold"),
        venues_table(pipe, now),
        consolidated_panel(pipe),
        ladders,
    ]
    mp = mm_panel(pipe)
    if mp is not None:
        parts.append(mp)
    return Group(*parts)
