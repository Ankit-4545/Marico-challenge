from app.catalog import Catalog


def test_exact_pack_resolves(store):
    r = Catalog(store).search("Parachute 500 ml")
    assert r["status"] == "resolved" and r["candidates"][0]["sku_id"] == "P001"


def test_small_bottle_is_ambiguous(store):
    r = Catalog(store).search("Parachute small bottle")
    assert r["status"] == "ambiguous"


def test_saffola_gold_size_ambiguous_without_history(store):
    r = Catalog(store).search("Saffola Gold")
    assert r["status"] == "ambiguous"
    assert {c["sku_id"] for c in r["candidates"]} >= {"P006", "P007"}


def test_history_tiebreak(store):
    r = Catalog(store).search("Saffola Gold", history_skus={"P006"})
    assert r["status"] == "resolved" and r["candidates"][0]["sku_id"] == "P006"
    assert r["assumed_from_history"]


def test_brand_variants(store):
    assert Catalog(store).search("Livon serum 100 ml")["candidates"][0]["sku_id"] == "P012"
    assert Catalog(store).search("Saffola Gold 5 litre")["candidates"][0]["sku_id"] == "P007"
    assert Catalog(store).search("Nihar 500 ml")["candidates"][0]["sku_id"] == "P018"


def test_core_variant_preferred_for_plain_pack(store):
    r = Catalog(store).search("Parachute 200 ml")
    assert r["status"] == "resolved" and r["candidates"][0]["sku_id"] == "P002"


def test_distinct_products_same_pack_stay_ambiguous(store):
    r = Catalog(store).search("Saffola 1 litre")
    assert r["status"] == "ambiguous"
    assert {"P006", "P008"} <= {c["sku_id"] for c in r["candidates"]}
