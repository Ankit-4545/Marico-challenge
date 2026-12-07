from app.quantity import interpret_quantity


def P(store, sku):
    return store.product(sku)


def test_plain_numbers(store):
    assert interpret_quantity("15", P(store, "P001")).units == 15
    assert interpret_quantity("pandrah", P(store, "P001")).units == 15
    assert interpret_quantity("fifteen pieces", P(store, "P001")).units == 15


def test_dozens(store):
    assert interpret_quantity("ek darjan", P(store, "P001")).units == 12
    assert interpret_quantity("aadha darjan", P(store, "P001")).units == 6
    assert interpret_quantity("2 dozen", P(store, "P001")).units == 24


def test_pack_size_phrase_not_confused_with_quantity(store):
    r = interpret_quantity("500 ml ke 15", P(store, "P001"))
    assert r.status == "ok" and r.units == 15


def test_litres_to_packs(store):
    assert interpret_quantity("10 litre", P(store, "P006")).units == 10   # 1 L packs
    assert interpret_quantity("10 litre", P(store, "P007")).units == 2    # 5 L packs
    assert interpret_quantity("7 litre", P(store, "P007")).status == "needs_clarification"


def test_boxes_need_clarification(store):
    r = interpret_quantity("10 box", P(store, "P001"))
    assert r.status == "needs_clarification" and r.units is None
    assert interpret_quantity("2 peti", P(store, "P001")).status == "needs_clarification"


def test_vague_needs_clarification(store):
    assert interpret_quantity("a few more than last time", P(store, "P001"), 12).status == "needs_clarification"
    assert interpret_quantity("thoda zyada bhej do", P(store, "P001"), 12).status == "needs_clarification"
    assert interpret_quantity("last time se 5 zyada", P(store, "P001"), 12).status == "needs_clarification"


def test_same_as_last(store):
    assert interpret_quantity("same as last time", P(store, "P001"), 12).units == 12


def test_tool_units(store):
    from app.quantity import normalise_unit_quantity
    assert normalise_unit_quantity(10, "litre", P(store, "P006")).units == 10
    assert normalise_unit_quantity(1, "litre", P(store, "P006")).units == 1
    assert normalise_unit_quantity(10, "litre", P(store, "P007")).units == 2
    assert normalise_unit_quantity(2, "dozen", P(store, "P001")).units == 24
    assert normalise_unit_quantity(10, "box", P(store, "P001")).status == "needs_clarification"
    assert normalise_unit_quantity(15, "piece", P(store, "P001")).units == 15
