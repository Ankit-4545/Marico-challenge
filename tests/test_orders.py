import pytest

from app.order_manager import OrderManager


def _retailer_with(store, predicate):
    for r in store.retailers.values():
        for sku in store.products:
            if predicate(store.stock(r.distributor_id, sku).available):
                return r, sku
    pytest.skip("no matching data")


def test_full_happy_path_and_record(store):
    r, sku = _retailer_with(store, lambda a: a >= 30)
    om = OrderManager(store, r, "CALL-T")
    assert om.set_line(sku, 10)["ok"]
    assert om.confirm("haan", "Hindi")["error"] == "not_read_back"
    assert om.read_back()["ok"]
    res = om.confirm("haan confirm kar do", "Hindi")
    assert res["ok"]
    rec = om.draft.order_record
    assert rec["retailer_id"] == r.retailer_id and rec["distributor_id"] == r.distributor_id
    assert rec["lines"][0]["quantity_units"] == 10
    assert rec["total_value_inr"] == 10 * store.product(sku).price
    assert rec["confirmation_status"] == "CONFIRMED_BY_RETAILER"


def test_change_after_readback_requires_new_readback(store):
    r, sku = _retailer_with(store, lambda a: a >= 30)
    om = OrderManager(store, r, "CALL-T")
    om.set_line(sku, 10)
    om.read_back()
    om.set_line(sku, 15)  # CS04 / CS17
    assert om.confirm("yes", "English")["error"] == "not_read_back"
    om.read_back()
    assert om.confirm("yes", "English")["ok"]
    assert om.draft.order_record["lines"][0]["quantity_units"] == 15


def test_out_of_stock_rejected(store):
    r, sku = _retailer_with(store, lambda a: a == 0)
    res = OrderManager(store, r, "CALL-T").set_line(sku, 1)
    assert not res["ok"] and res["error"] == "out_of_stock"


def test_exceeds_stock_rejected(store):
    r, sku = _retailer_with(store, lambda a: 0 < a < 50)
    avail = store.stock(r.distributor_id, sku).available
    res = OrderManager(store, r, "CALL-T").set_line(sku, avail + 1)
    assert not res["ok"] and res["error"] == "exceeds_stock" and res["available"] == avail


def test_stock_reserved_after_confirm(store):
    r, sku = _retailer_with(store, lambda a: a >= 30)
    before = store.stock(r.distributor_id, sku).available
    om = OrderManager(store, r, "CALL-T")
    om.set_line(sku, 5); om.read_back(); om.confirm("yes", "English")
    assert store.stock(r.distributor_id, sku).available == before - 5
