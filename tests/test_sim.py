import pytest

from venue_book_mm.sim import PaperExchange
from venue_book_mm.strategy import Quote
from venue_book_mm.types import Trade

Q = Quote(bid=99.0, ask=101.0, size=1.0, reservation=100.0, spread_bps=200.0)


def trade(ts, px, qty, aggressor):
    return Trade("v", ts, px, qty, aggressor)


def test_orders_not_live_until_latency_elapsed():
    ex = PaperExchange(maker_fee_bps=0, latency_s=0.1)
    ex.submit(Q, 0.0)
    assert ex.on_trade(trade(0.05, 98.0, 1, "sell"), 100.0) == []
    assert len(ex.on_trade(trade(0.11, 98.0, 1, "sell"), 100.0)) == 1


def test_strictly_through_vs_optimistic_touch():
    strict, opt = PaperExchange(0, 0.0), PaperExchange(0, 0.0, optimistic=True)
    for ex in (strict, opt):
        ex.submit(Q, 0.0)
    assert strict.on_trade(trade(1, 99.0, 1, "sell"), 100.0) == []
    assert len(opt.on_trade(trade(1, 99.0, 1, "sell"), 100.0)) == 1


def test_partial_fill_and_accounting():
    ex = PaperExchange(maker_fee_bps=1.0, latency_s=0.0)
    ex.submit(Q, 0.0)
    f = ex.on_trade(trade(1, 98.5, 0.4, "sell"), 100.0)[0]
    assert f.qty == 0.4 and f.price == 99.0 and f.side == "buy"
    assert ex.position == pytest.approx(0.4)
    fee = 99.0 * 0.4 * 1e-4
    assert ex.cash == pytest.approx(-99.0 * 0.4 - fee)
    assert ex.live["buy"].qty == pytest.approx(0.6)
    assert f.edge == pytest.approx((100.0 - 99.0) * 0.4)


def test_round_trip_pnl_equals_captured_spread_minus_fees():
    ex = PaperExchange(maker_fee_bps=1.0, latency_s=0.0)
    ex.submit(Q, 0.0)
    ex.on_trade(trade(1, 98.0, 1, "sell"), 100.0)
    ex.on_trade(trade(2, 102.0, 1, "buy"), 100.0)
    assert ex.position == 0
    assert ex.equity(100.0) == pytest.approx(2.0 - ex.fees)
    assert ex.fees == pytest.approx((99.0 + 101.0) * 1e-4)


def test_cancel_takes_effect_only_after_latency():
    ex = PaperExchange(0, 0.1)
    ex.submit(Q, 0.0)
    ex.advance(0.2)
    ex.submit(None, 1.0)
    assert len(ex.on_trade(trade(1.05, 98.0, 1, "sell"), 100.0)) == 1  # old quote still live
    ex.submit(Q, 1.06)
    assert ex.live["buy"] is None  # filled completely, replacement not live yet
