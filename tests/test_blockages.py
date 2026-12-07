"""Tests for supply blockages (e.g. a closed port) and temporary item overrides."""

from dataclasses import replace

from copilot.models import ItemKind, ItemOverride, ScheduledReceipt, Supplier, SupplyBlockage
from copilot.planning import plan

from .test_engine import day, make_ds, make_item, order


def closed_s1(start, end):
    return SupplyBlockage(frozenset({"S1"}), day(start), day(end), "port closed")


def raw_dataset(order_due=12, lead=10, blockage=None, **kwargs):
    ds = make_ds([make_item("RM", ItemKind.RAW, lead=lead)], orders=[order("O1", "RM", 10, day(order_due))], **kwargs)
    if blockage:
        ds = replace(ds, blockages=[blockage])
    return ds


def test_a_shipment_arriving_during_the_closure_waits_until_it_reopens():
    # Needed day 12, lead 10 -> released day 2, would arrive day 12.
    # Port closed days 8-14, so it waits until day 15: 3 days late.
    (result,) = plan(raw_dataset(blockage=closed_s1(8, 14))).order_results
    assert result.ready_date == day(15)
    assert result.late_days == 3
    assert result.cause_chain == ["RM"]


def test_a_closure_that_ends_before_arrival_changes_nothing():
    (result,) = plan(raw_dataset(blockage=closed_s1(0, 4))).order_results
    assert result.late_days == 0


def test_a_closure_that_starts_after_arrival_changes_nothing():
    (result,) = plan(raw_dataset(blockage=closed_s1(20, 25))).order_results
    assert result.late_days == 0


def test_a_closure_at_a_different_supplier_changes_nothing():
    ds = raw_dataset(blockage=SupplyBlockage(frozenset({"S2"}), day(8), day(14)))
    ds.suppliers["S2"] = Supplier("S2", "S2", "Mumbai", "India", 5)
    assert plan(ds).order_results[0].late_days == 0


def test_an_open_shipment_already_on_its_way_is_also_held_up():
    receipts = [ScheduledReceipt("R1", "RM", 10, day(10))]
    # Without the closure the receipt (day 10) covers an order due day 12: nothing to plan.
    assert plan(raw_dataset(receipts=receipts)).planned_orders == []
    # With the closure (days 8-14) the receipt is held to day 15, too late, so an order is planned.
    held = plan(raw_dataset(blockage=closed_s1(8, 14), receipts=receipts))
    assert len(held.planned_orders) == 1


def test_air_freight_override_skips_the_closure():
    ds = raw_dataset(blockage=closed_s1(8, 14))
    ds = replace(ds, item_overrides=[ItemOverride("RM", day(0), day(20), 5, "air", None, "air")])
    (result,) = plan(ds).order_results
    assert result.late_days == 0


def test_override_applies_only_to_orders_needed_inside_its_window():
    # Lead time is 10 normally, 2 inside the override window (days 0-10).
    ds = make_ds(
        [make_item("RM", ItemKind.RAW, lead=10)],
        orders=[order("EARLY", "RM", 5, day(8)), order("LATE", "RM", 5, day(30))],
    )
    ds = replace(ds, item_overrides=[ItemOverride("RM", day(0), day(10), lead_time_days=2)])
    by_need = {po.need_date: po for po in plan(ds).planned_orders}
    assert by_need[day(8)].lead_time_days == 2 and by_need[day(8)].release_date == day(6)
    assert by_need[day(30)].lead_time_days == 10 and by_need[day(30)].release_date == day(20)


def test_switching_supplier_for_a_window_avoids_a_closed_port():
    ds = raw_dataset(blockage=closed_s1(8, 14))
    ds.suppliers["S2"] = Supplier("S2", "S2", "Mumbai", "India", 5)
    ds = replace(ds, item_overrides=[ItemOverride("RM", day(0), day(20), 10, None, "S2", "alternate")])
    assert plan(ds).order_results[0].late_days == 0


def test_two_overlapping_closures_chain_together():
    # Arrival day 12 is inside 8-14, pushed to 15, which is inside 15-17, pushed to 18.
    ds = replace(raw_dataset(), blockages=[closed_s1(8, 14), closed_s1(15, 17)])
    assert plan(ds).order_results[0].ready_date == day(18)


def test_blockage_validation_rejects_bad_data():
    import pytest

    ds = replace(raw_dataset(), blockages=[SupplyBlockage(frozenset({"NOPE"}), day(0), day(5))])
    with pytest.raises(ValueError, match="unknown supplier"):
        plan(ds)
    ds = replace(raw_dataset(), blockages=[closed_s1(9, 3)])
    with pytest.raises(ValueError, match="end before"):
        plan(ds)
