from decimal import Decimal as D

from venue_book_mm.book import ASK, BID, OrderBook


def make() -> OrderBook:
    b = OrderBook()
    b.load(
        [(D("99"), D("1")), (D("98"), D("2")), (D("97"), D("3"))],
        [(D("101"), D("1")), (D("102"), D("2")), (D("103"), D("3"))],
    )
    return b


def test_best_and_ordering():
    b = make()
    assert b.best_bid() == (D("99"), D("1"))
    assert b.best_ask() == (D("101"), D("1"))
    assert [lv.price for lv in b.bids()] == [D("99"), D("98"), D("97")]
    assert [lv.price for lv in b.asks(2)] == [D("101"), D("102")]


def test_set_replaces_absolute_quantity_and_zero_deletes():
    b = make()
    b.set_level(BID, D("99"), D("5"))
    assert b.best_bid().qty == D("5")
    b.set_level(BID, D("99"), D("0"))
    assert b.best_bid().price == D("98")
    b.set_level(BID, D("12345"), D("0"))  # deleting an unknown level is a no-op
    assert len(b) == 5


def test_new_level_inside_spread_becomes_best():
    b = make()
    b.set_level(ASK, D("100.5"), D("1"))
    assert b.best_ask().price == D("100.5")
    assert not b.is_crossed


def test_crossed_detection():
    b = make()
    b.set_level(BID, D("101"), D("1"))
    assert b.is_crossed


def test_truncate_keeps_best_levels():
    b = make()
    b.truncate(2)
    assert [lv.price for lv in b.bids()] == [D("99"), D("98")]
    assert [lv.price for lv in b.asks()] == [D("101"), D("102")]


def test_empty_book():
    b = OrderBook()
    assert b.best_bid() is None and b.best_ask() is None and b.is_empty and not b.is_crossed
