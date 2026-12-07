"""A second supplier and the order-splitting rule.

Raw item R: primary S1 (lead 10 days), alternate S2 (lead 14 days), lot size 10. Customer orders are placed straight on R so
each test is one planned order or two. START is Monday 4 Jan 2027.
"""

from datetime import date, timedelta
from math import ceil

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from copilot.models import CustomerOrder, Dataset, Item, ItemKind, ItemOverride, Supplier, SupplyBlockage
from copilot.planning import plan

START = date(2027, 1, 4)


def day(n: int) -> date:
    return START + timedelta(days=n)


def raw(share=0.6, min_qty=50, lot=10, alternate="S2", supplier="S1", alt_lead=14):
    return Item(
        "R", "R", ItemKind.RAW, 10, lot, 0, supplier, "sea", "calendar", None, 0.0,
        alternate, alt_lead if alternate else None, share, min_qty,
    )


def dataset(item, qty, due=30, blockages=(), overrides=()):
    return Dataset(
        plan_start=START,
        suppliers={
            "S1": Supplier("S1", "S1", "Chennai", "India", 10),
            "S2": Supplier("S2", "S2", "Mundra", "India", 14),
        },
        items={"R": item},
        bom=[],
        inventory={},
        customer_orders=[CustomerOrder("O1", "C", "R", qty, day(due))] if qty else [],
        blockages=list(blockages),
        item_overrides=list(overrides),
    )


def parts(result):
    return sorted((po.supplier_id, po.qty) for po in result.planned_orders)


def test_without_an_alternate_everything_goes_to_the_primary():
    result = plan(dataset(raw(alternate=None), 100))
    assert parts(result) == [("S1", 100)]


def test_a_share_of_one_never_splits_even_with_an_alternate():
    assert parts(plan(dataset(raw(share=1.0), 100))) == [("S1", 100)]


def test_an_order_at_or_above_the_minimum_is_split_by_share_in_whole_lots():
    # 100 units = 10 lots. Primary share 0.6 = 6 lots = 60, alternate 40.
    result = plan(dataset(raw(), 100))
    assert parts(result) == [("S1", 60), ("S2", 40)]
    assert result.order_results[0].late_days == 0


def test_the_minimum_is_inclusive_and_an_order_below_it_is_not_split():
    assert parts(plan(dataset(raw(min_qty=50), 50))) == [("S1", 30), ("S2", 20)]
    assert parts(plan(dataset(raw(min_qty=50), 40))) == [("S1", 40)]


def test_the_primary_share_is_rounded_up_to_a_whole_lot():
    # 70 units = 7 lots; 0.6 x 7 = 4.2, rounded up to 5 lots for the primary and 2 for the alternate.
    assert parts(plan(dataset(raw(), 70))) == [("S1", 50), ("S2", 20)]


def test_an_order_is_rounded_up_to_the_lot_before_it_is_split():
    assert parts(plan(dataset(raw(), 95))) == [("S1", 60), ("S2", 40)]


def test_a_single_lot_cannot_be_split():
    assert parts(plan(dataset(raw(min_qty=0), 10))) == [("S1", 10)]


def test_a_blocked_primary_sends_everything_to_the_alternate_when_it_arrives_earlier():
    # S1's port is closed from day 28 to 40: a shipment due day 30 would wait until day 41. S2 lands on day 30.
    closure = SupplyBlockage(frozenset({"S1"}), day(28), day(40), "port closed")
    result = plan(dataset(raw(), 100, blockages=[closure]))
    assert parts(result) == [("S2", 100)]
    assert result.order_results[0].late_days == 0


def test_a_blockage_that_does_not_touch_the_arrival_does_not_trigger_the_switch():
    closure = SupplyBlockage(frozenset({"S1"}), day(50), day(60))
    assert parts(plan(dataset(raw(), 100, blockages=[closure]))) == [("S1", 60), ("S2", 40)]


def test_when_the_alternate_is_blocked_too_the_normal_split_rule_applies():
    closure = SupplyBlockage(frozenset({"S1", "S2"}), day(28), day(40))
    result = plan(dataset(raw(), 100, blockages=[closure]))
    assert parts(result) == [("S1", 60), ("S2", 40)]
    assert result.order_results[0].late_days == 11  # both wait for day 41, and the order was due on day 30


def test_a_blocked_primary_goes_to_a_slower_alternate_when_that_still_lands_earlier_than_the_wait():
    # Due day 10. The alternate (14 days) cannot be released before today, so lands on day 14: 4 days late.
    # The primary lands on day 10, inside the closure, and waits until day 41. The alternate is still earlier.
    closure = SupplyBlockage(frozenset({"S1"}), day(8), day(40))
    result = plan(dataset(raw(share=1.0), 100, due=10, blockages=[closure]))
    assert parts(result) == [("S2", 100)]
    assert result.order_results[0].late_days == 4


def test_the_alternate_is_not_used_when_the_primary_is_blocked_but_the_alternate_would_not_land_earlier():
    # The closure ends on day 12, so the primary lands on day 13. The alternate lands on day 14, which is not earlier.
    closure = SupplyBlockage(frozenset({"S1"}), day(8), day(12))
    result = plan(dataset(raw(share=1.0), 100, due=10, blockages=[closure]))
    assert parts(result) == [("S1", 100)]
    assert result.order_results[0].late_days == 3


def test_an_explicit_supplier_switch_overrides_the_rule():
    switch = ItemOverride("R", day(0), day(60), supplier_id="S2", label="switch supplier")
    result = plan(dataset(raw(), 100, overrides=[switch]))
    assert parts(result) == [("S2", 100)]


def test_the_split_order_is_ready_when_its_slower_part_arrives():
    # Need on day 12: the primary part (lead 10) is released on day 2 and lands on time. The alternate part (lead 14) cannot
    # be released before today, so it lands on day 14 and the customer order is 2 days late.
    result = plan(dataset(raw(), 100, due=12))
    assert result.order_results[0].late_days == 2


def test_a_bought_item_with_no_supplier_is_reported():
    item = Item("R", "R", ItemKind.RAW, 10, 10, 0, None)
    result = plan(dataset(item, 100))
    assert result.unsourced_items == ["R"]
    assert parts(plan(dataset(raw(), 100))) and plan(dataset(raw(), 100)).unsourced_items == []


def test_zero_demand_plans_nothing():
    result = plan(dataset(raw(), 0))
    assert result.planned_orders == [] and result.unsourced_items == []


def test_validation_of_second_supplier_data():
    with pytest.raises(ValueError, match="unknown alternate supplier"):
        plan(dataset(raw(alternate="S9"), 100))
    with pytest.raises(ValueError, match="differ from the primary"):
        plan(dataset(raw(alternate="S1"), 100))
    with pytest.raises(ValueError, match="alternate_lead_time_days"):
        plan(dataset(raw(alt_lead=-1), 100))
    with pytest.raises(ValueError, match="split_share"):
        plan(dataset(raw(share=0.0), 100))
    with pytest.raises(ValueError, match="split_share"):
        plan(dataset(raw(share=1.5), 100))
    with pytest.raises(ValueError, match="split_min_qty"):
        plan(dataset(raw(min_qty=-1), 100))
    with pytest.raises(ValueError, match="primary supplier"):
        plan(dataset(raw(supplier=None), 100))
    finished = Item("R", "R", ItemKind.FINISHED, 5, 1, 0, None, "sea", "calendar", None, 0.0, "S2", 5)
    with pytest.raises(ValueError, match="bought item"):
        plan(dataset(finished, 100))


def test_defaults_are_unchanged():
    item = Item("R", "R", ItemKind.RAW, 10, 10, 0, "S1")
    assert item.alternate_supplier_id is None and item.split_share == 1.0 and item.split_min_qty == 0


@given(
    qty=st.integers(1, 2000),
    lot=st.sampled_from([1, 5, 10, 25]),
    share=st.floats(0.05, 1.0),
    min_qty=st.integers(0, 500),
)
@settings(max_examples=250, deadline=None)
def test_parts_always_cover_the_requirement_in_whole_lots_and_respect_the_minimum(qty, lot, share, min_qty):
    result = plan(dataset(raw(share=share, min_qty=min_qty, lot=lot), qty))
    quantities = [po.qty for po in result.planned_orders]
    assert sum(quantities) == ceil(qty / lot) * lot        # covers the requirement, and nothing is over-ordered
    assert all(q % lot == 0 and q > 0 for q in quantities)  # whole lots, no empty part
    if len(quantities) == 2:
        assert sum(quantities) >= min_qty                   # never split below the minimum
        assert share < 1.0
        primary = next(po.qty for po in result.planned_orders if po.supplier_id == "S1")
        assert primary >= share * sum(quantities) - 1e-6   # the primary keeps at least its share
