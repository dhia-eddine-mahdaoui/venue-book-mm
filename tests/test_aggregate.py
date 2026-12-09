from decimal import Decimal as D

from venue_book_mm.aggregate import consolidate
from venue_book_mm.pipeline import Pipeline, make_market


def seed(market, venue, bid, ask, ts=100.0, bq="1", aq="1"):
    st = market.venues[venue]
    st.sync.book.load([(D(str(bid)), D(bq))], [(D(str(ask)), D(aq))])
    st.sync._synced = True  # type: ignore[attr-defined]
    st.sync._last_u = 1  # type: ignore[attr-defined]
    st.last_msg_ts = ts


def test_best_prices_come_from_different_venues():
    m = make_market()
    seed(m, "binance", 100.0, 100.2)
    seed(m, "kraken", 100.1, 100.3)
    c = consolidate(m, 100.0)
    assert (c.bid.venue, c.bid.price) == ("kraken", 100.1)
    assert (c.ask.venue, c.ask.price) == ("binance", 100.2)
    assert round(c.mid, 6) == 100.15 and c.arb is None


def test_arb_net_of_fees():
    m = make_market({"binance": 1.0, "kraken": 1.0})
    seed(m, "binance", 99.0, 100.0, bq="2", aq="3")
    seed(m, "kraken", 100.5, 101.0, bq="1.5", aq="1")  # kraken bid > binance ask by 50 bps
    c = consolidate(m, 100.0)
    assert c.crossed
    a = c.arb
    assert (a.buy_venue, a.sell_venue) == ("binance", "kraken")
    assert a.size == 1.5
    assert round(a.gross_bps, 6) == 50.0 and round(a.net_bps, 6) == 48.0 and a.profitable


def test_small_cross_is_gross_only():
    m = make_market({"binance": 1.0, "kraken": 1.0})
    seed(m, "binance", 99.0, 100.00)
    seed(m, "kraken", 100.01, 101.0)  # 1 bp gross < 2 bp fees
    a = consolidate(m, 100.0).arb
    assert a is not None and not a.profitable


def test_stale_venues_excluded():
    m = make_market()
    seed(m, "binance", 100.0, 100.2, ts=100.0)
    seed(m, "kraken", 100.1, 100.3, ts=90.0)  # silent for 10 s
    c = consolidate(m, 100.0, max_age_s=5.0)
    assert c.venues == ("binance",)
    assert consolidate(m, 200.0, max_age_s=5.0) is None


def test_crossed_local_book_excluded():
    m = make_market()
    seed(m, "binance", 100.0, 99.0)
    assert consolidate(m, 100.0) is None


def test_recorded_session_end_to_end(records):
    p = Pipeline(make_market())
    for r in records:
        p.process(r.venue, r.raw, r.ts, r.kind)
    assert p.cons is not None and set(p.cons.venues) == {"binance", "kraken"}
    assert all(v.resyncs == 0 for v in p.venue_states)
    assert p.arb.episodes_gross >= p.arb.episodes_net
