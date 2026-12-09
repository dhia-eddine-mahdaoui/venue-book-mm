# venue-book-mm

Real-time crypto market data and market making across exchanges. Keeps live order books for Binance and Kraken, combines them into one view, spots cross-venue arbitrage and runs a paper-trading market maker on top, all from public feeds with no API keys.

![Live view](docs/live.svg)

## Features

- **Correct local order books** from the Binance and Kraken websocket feeds: snapshot and diff stitching, Binance sequence checks, Kraken CRC32 checksums and automatic resync.
- **Consolidated best bid/offer** across venues with staleness and crossed-book guards.
- **Cross-venue arbitrage signal** net of taker fees, counted per episode.
- **Avellaneda-Stoikov market maker** with inventory limits, running in a paper exchange driven by the live trade tape (latency, partial fills, fees).
- **Record and replay**: raw feed traffic is recorded and replayed through the same code path for backtesting.
- Terminal live view, CLI, fully typed (`mypy --strict`).

![Backtest](docs/backtest.svg)

## Installation

Requires Python 3.11+.

```bash
git clone https://github.com/dhia-eddine-mahdaoui/venue-book-mm.git
cd venue-book-mm
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## Usage

```bash
vbm live                                             # live view + paper market maker (Ctrl-C to quit)
vbm live --symbol ETH/USDT                           # another pair
vbm live --plain --duration 30                       # one log line per second
vbm live --no-mm --record recordings/btc.jsonl.gz    # market data only, recording
vbm record -o recordings/btc.jsonl.gz --duration 300 # headless recorder
vbm backtest recordings/btc.jsonl.gz --gamma 0.01,0.1,1
```

A real 25-second recording ships with the repo, so you can backtest right away:

```bash
vbm backtest tests/fixtures/session.jsonl.gz
```

Strategy and simulator options (`--gamma --k --horizon --size --max-lots --maker-bps --latency-ms --optimistic`) are listed in `vbm live -h`. Exchange endpoints can be overridden with `VBM_BINANCE_WS`, `VBM_BINANCE_REST` and `VBM_KRAKEN_WS`.

## Tests

```bash
pytest          # runs offline against recorded data
mypy src
```

## Project layout

| Module | |
| --- | --- |
| `book.py` | order book with exact decimal price levels |
| `venues/binance.py` | Binance snapshot + diff synchronisation |
| `venues/kraken.py` | Kraken synchronisation with checksum verification |
| `market.py` | routes raw messages to each venue, health counters |
| `aggregate.py` | consolidated BBO and arbitrage detection |
| `strategy.py` | Avellaneda-Stoikov quoting, volatility estimator |
| `sim.py` | paper exchange and PnL/inventory statistics |
| `pipeline.py` | single entry point for live, recorded and replayed data |
| `feeds.py` | websocket/REST I/O with reconnect and backoff |
| `recorder.py`, `replay.py` | recorder and backtest driver |
| `view.py`, `cli.py` | terminal UI and CLI |
