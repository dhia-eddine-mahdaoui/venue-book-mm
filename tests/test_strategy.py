import math

import pytest

from venue_book_mm.strategy import ASParams, VolEstimator, compute_quote

P = ASParams(gamma=0.1, k=1.5, horizon_s=60, order_size=0.01, max_lots=5, tick=0.01, min_half_spread_bps=0.1)


def test_flat_inventory_quotes_symmetric_around_fair():
    q = compute_quote(P, 50_000.0, 0.0, sigma_bps=0.5)
    assert q.reservation == pytest.approx(50_000.0)
    assert 50_000 - q.bid == pytest.approx(q.ask - 50_000, abs=0.011)
    assert q.bid < 50_000 < q.ask


def test_long_inventory_skews_quotes_down_and_short_up():
    flat = compute_quote(P, 50_000.0, 0.0, 0.5)
    long_ = compute_quote(P, 50_000.0, 0.03, 0.5)
    short = compute_quote(P, 50_000.0, -0.03, 0.5)
    assert long_.bid < flat.bid and long_.ask < flat.ask  # eager to sell, reluctant to buy
    assert short.bid > flat.bid and short.ask > flat.ask
    assert long_.spread_bps == pytest.approx(flat.spread_bps)


def test_spread_matches_closed_form_and_widens_with_volatility():
    sigma = 0.5
    q = compute_quote(P, 50_000.0, 0.0, sigma)
    expected = P.gamma * sigma**2 * P.horizon_s + (2 / P.gamma) * math.log(1 + P.gamma / P.k)
    assert q.spread_bps == pytest.approx(expected)
    assert compute_quote(P, 50_000.0, 0.0, 1.0).spread_bps > q.spread_bps


def test_side_withdrawn_at_inventory_limit():
    assert compute_quote(P, 50_000.0, 0.05, 0.5).bid is None
    assert compute_quote(P, 50_000.0, 0.05, 0.5).ask is not None
    assert compute_quote(P, 50_000.0, -0.05, 0.5).ask is None


def test_quotes_on_tick_grid_and_never_cross():
    q = compute_quote(P, 50_000.123, 0.0, 0.5)
    for px in (q.bid, q.ask):
        assert round(px / P.tick) * P.tick == pytest.approx(px)
    assert q.bid < q.ask


def test_vol_estimator_recovers_known_volatility():
    v = VolEstimator(halflife_s=60, sample_s=1.0, floor_bps=0.0, warmup=5)
    mid, sign = 50_000.0, 1
    for t in range(200):  # +/- 1 bp every second -> sigma = 1 bp / sqrt(s)
        mid *= 1 + sign * 1e-4
        sign = -sign
        v.update(float(t), mid)
    assert v.sigma_bps == pytest.approx(1.0, rel=0.05)


def test_vol_floor_during_warmup():
    assert VolEstimator(floor_bps=0.3).sigma_bps == 0.3
