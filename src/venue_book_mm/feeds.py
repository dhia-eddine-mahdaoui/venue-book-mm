from __future__ import annotations

import asyncio
import json
import logging
import os
import time

import aiohttp

from venue_book_mm.pipeline import Pipeline
from venue_book_mm.venues import binance, kraken

log = logging.getLogger("vbm.feeds")

BINANCE_WS = os.environ.get("VBM_BINANCE_WS", binance.WS_URL)
BINANCE_REST = os.environ.get("VBM_BINANCE_REST", binance.REST_URL)
KRAKEN_WS = os.environ.get("VBM_KRAKEN_WS", kraken.WS_URL)

IDLE_TIMEOUT_S = 15.0  # no frame at all from a liquid pair for this long -> reconnect


async def _fetch_binance_snapshot(
    session: aiohttp.ClientSession, pipe: Pipeline, symbol: str, limit: int, stop: asyncio.Event
) -> None:
    """Fetch + apply a REST snapshot; retry while it is older than the buffered stream."""
    url = f"{BINANCE_REST}/api/v3/depth"
    params = {"symbol": binance.stream_symbol(symbol).upper(), "limit": str(limit)}
    for attempt in range(10):
        if stop.is_set():
            return
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            resp.raise_for_status()
            raw = await resp.text()
        res = pipe.process("binance", raw, time.time(), kind="snapshot")
        if not res.resync:
            return
        await asyncio.sleep(0.2 * (attempt + 1))
    raise RuntimeError("could not stitch a Binance snapshot to the stream")


async def binance_feed(
    session: aiohttp.ClientSession, pipe: Pipeline, symbol: str, stop: asyncio.Event, snapshot_limit: int = 1000
) -> None:
    st = pipe.market.venues["binance"]
    s = binance.stream_symbol(symbol)
    url = f"{BINANCE_WS}/stream?streams={s}@depth@100ms/{s}@trade"
    backoff = 1.0
    while not stop.is_set():
        snap: asyncio.Task[None] | None = None
        try:
            async with session.ws_connect(url, heartbeat=20) as ws:
                st.connected, backoff = True, 1.0
                st.sync.reset()
                snap = asyncio.create_task(_fetch_binance_snapshot(session, pipe, symbol, snapshot_limit, stop))
                while not stop.is_set():
                    msg = await ws.receive(timeout=IDLE_TIMEOUT_S)
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        break
                    res = pipe.process("binance", msg.data, time.time())
                    if res.resync and snap.done():
                        # sequence gap: book already discarded, events are buffering again
                        snap = asyncio.create_task(_fetch_binance_snapshot(session, pipe, symbol, snapshot_limit, stop))
                    if snap.done() and snap.exception():
                        raise snap.exception()  # type: ignore[misc]
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as exc:
            st.last_reason = f"{type(exc).__name__}: {exc}"
            st.errors += 1
            log.warning("binance feed error: %s", st.last_reason)
        finally:
            st.connected = False
            st.sync.reset()
            if snap is not None and not snap.done():
                snap.cancel()
        if not stop.is_set():
            await _sleep_or_stop(stop, backoff)
            backoff = min(backoff * 2, 30.0)


async def kraken_feed(
    session: aiohttp.ClientSession, pipe: Pipeline, symbol: str, stop: asyncio.Event, depth: int = 25
) -> None:
    st = pipe.market.venues["kraken"]
    backoff = 1.0
    while not stop.is_set():
        try:
            async with session.ws_connect(KRAKEN_WS, heartbeat=20) as ws:
                st.connected, backoff = True, 1.0
                st.sync.reset()
                for sub in kraken.subscribe_messages(symbol, depth):
                    await ws.send_str(json.dumps(sub))
                while not stop.is_set():
                    msg = await ws.receive(timeout=IDLE_TIMEOUT_S)
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        break
                    res = pipe.process("kraken", msg.data, time.time())
                    if res.resync:
                        break  # checksum failed: reconnect -> fresh snapshot
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            st.last_reason = f"{type(exc).__name__}: {exc}"
            st.errors += 1
            log.warning("kraken feed error: %s", st.last_reason)
        finally:
            st.connected = False
            st.sync.reset()
        if not stop.is_set():
            await _sleep_or_stop(stop, backoff)
            backoff = min(backoff * 2, 30.0)


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def ticker(pipe: Pipeline, stop: asyncio.Event, interval: float = 0.25) -> None:
    """Drives time-based logic (stale-data detection, quote pulling) when feeds are quiet."""
    while not stop.is_set():
        pipe.tick(time.time())
        await _sleep_or_stop(stop, interval)


async def run_feeds(pipe: Pipeline, symbol: str, stop: asyncio.Event) -> list[asyncio.Task[None]]:
    """Start both venue feeds and the ticker; caller awaits/cancels the returned tasks."""
    session = aiohttp.ClientSession()
    workers = [
        asyncio.create_task(binance_feed(session, pipe, symbol, stop)),
        asyncio.create_task(kraken_feed(session, pipe, symbol, stop)),
        asyncio.create_task(ticker(pipe, stop)),
    ]

    async def closer() -> None:
        await asyncio.gather(*workers, return_exceptions=True)
        await session.close()

    return [*workers, asyncio.create_task(closer())]
