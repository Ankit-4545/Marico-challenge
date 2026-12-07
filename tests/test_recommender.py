from app.call_planner import CallPlanner
from app.crm import CRM
from app.recommender import Recommender


def test_replenishment_never_exceeds_stock(store):
    rec = Recommender(store)
    for rid, r in store.retailers.items():
        for x in rec.replenishment(rid, top_n=20):
            assert x["suggested_qty"] <= store.stock(r.distributor_id, x["sku_id"]).available


def test_cross_sell_in_stock_and_excludes_cart(store):
    rec = Recommender(store)
    for rid, r in list(store.retailers.items())[:30]:
        for x in rec.cross_sell(rid, exclude_skus={"P001"}):
            assert x["sku_id"] != "P001"
            assert store.stock(r.distributor_id, x["sku_id"]).available > 0


def test_plan_excludes_dnc(store, tmp_outputs):
    plan = CallPlanner(store, CRM(tmp_outputs / "events.jsonl")).plan()
    planned = {c["retailer_id"] for c in plan["calls"]}
    for rid, r in store.retailers.items():
        if r.do_not_call:
            assert rid not in planned
    scores = [c["priority_score"] for c in plan["calls"]]
    assert scores == sorted(scores, reverse=True)
