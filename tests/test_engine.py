"""Tests for the planning engine.

Each test builds a tiny supply chain and checks the answer against a number
worked out by hand (the working is in the comments).
"""

from datetime import date, timedelta

import pytest

from copilot.models import (
    BomLine,
    CustomerOrder,
    Dataset,
    Item,
    ItemKind,
    ScheduledReceipt,
)
from copilot.planning import plan, reorder_point

START = date(2027, 1, 4)


def day(n: int) -> date:
    return START + timedelta(days=n)


def make_item(item_id, kind=ItemKind.RAW, lead=5, lot=1, safety=0):
    supplier = "S1" if kind is ItemKind.RAW else None
    return Item(item_id, item_id, kind, lead, lot, safety, supplier)


def make_ds(items, bom=(), inventory=None, orders=(), receipts=()):
    from copilot.models import Supplier

    return Dataset(
        plan_start=START,
        suppliers={"S1": Supplier("S1", "S1", "Chennai", "India", 10)},
        items={i.id: i for i in items},
        bom=list(bom),
        inventory=inventory or {},
        customer_orders=list(orders),
        scheduled_receipts=list(receipts),
    )


def order(order_id, item_id, qty, due):
    return CustomerOrder(order_id, "Customer", item_id, qty, due)


# ---- netting against stock -------------------------------------------------


def test_stock_covers_order_so_nothing_is_planned():
    ds = make_ds([make_item("A", ItemKind.FINISHED)], inventory={"A": 100}, orders=[order("O1", "A", 50, day(5))])
    result = plan(ds)
    assert result.planned_orders == []
    assert result.order_results[0].late_days == 0


def test_shortfall_creates_planned_order_rounded_up_to_lot_size():
    # Stock 20, order 60 -> shortfall 40. Lot size 25, so 2 lots = 50.
    # Needed on day 30, lead time 5 -> release on day 25.
    ds = make_ds(
        [make_item("A", ItemKind.FINISHED, lead=5, lot=25)],
        inventory={"A": 20},
        orders=[order("O1", "A", 60, day(30))],
    )
    result = plan(ds)
    (po,) = result.planned_orders
    assert po.qty == 50
    assert po.need_date == day(30)
    assert po.release_date == day(25)
    assert po.action == "make"
    assert result.order_results[0].late_days == 0


def test_safety_stock_is_never_used_to_serve_orders():
    # On hand 30, safety 10 -> only 20 usable. Order 25 -> shortfall 5. Lot 10 -> order 10.
    ds = make_ds(
        [make_item("A", ItemKind.FINISHED, lead=3, lot=10, safety=10)],
        inventory={"A": 30},
        orders=[order("O1", "A", 25, day(20))],
    )
    (po,) = plan(ds).planned_orders
    assert po.qty == 10


def test_items_below_safety_stock_are_reported():
    ds = make_ds([make_item("A", ItemKind.FINISHED, safety=10)], inventory={"A": 4})
    assert plan(ds).below_safety_stock == ["A"]


# ---- scheduled receipts ----------------------------------------------------


def test_scheduled_receipt_arriving_in_time_is_used():
    ds = make_ds(
        [make_item("A", ItemKind.FINISHED)],
        orders=[order("O1", "A", 100, day(12))],
        receipts=[ScheduledReceipt("R1", "A", 100, day(10))],
    )
    result = plan(ds)
    assert result.planned_orders == []
    assert result.order_results[0].late_days == 0


def test_scheduled_receipt_arriving_too_late_does_not_help():
    # Receipt lands on day 10 but the order is due day 5, so a new order is planned.
    ds = make_ds(
        [make_item("A", ItemKind.FINISHED, lead=2)],
        orders=[order("O1", "A", 100, day(5))],
        receipts=[ScheduledReceipt("R1", "A", 100, day(10))],
    )
    assert len(plan(ds).planned_orders) == 1


def test_extra_quantity_from_lot_rounding_serves_the_next_order():
    # Lot size 50. First order of 30 plans 50; the 20 left over covers the second order of 15.
    ds = make_ds(
        [make_item("A", ItemKind.FINISHED, lead=2, lot=50)],
        orders=[order("O1", "A", 30, day(10)), order("O2", "A", 15, day(12))],
    )
    result = plan(ds)
    assert len(result.planned_orders) == 1
    assert result.planned_orders[0].qty == 50


# ---- BOM explosion ---------------------------------------------------------


def test_bom_explosion_creates_component_orders_at_release_date():
    # A needs 2 of B. Order 10 A due day 20, lead 5 -> A release day 15, needs 20 B on day 15.
    # B stock 5 -> shortfall 15, lot 10 -> order 20, release day 15 - 4 = day 11.
    a = make_item("A", ItemKind.FINISHED, lead=5)
    b = make_item("B", ItemKind.RAW, lead=4, lot=10)
    ds = make_ds([a, b], bom=[BomLine("A", "B", 2)], inventory={"B": 5}, orders=[order("O1", "A", 10, day(20))])
    result = plan(ds)
    by_item = {po.item_id: po for po in result.planned_orders}
    assert by_item["A"].qty == 10 and by_item["A"].release_date == day(15)
    assert by_item["B"].qty == 20
    assert by_item["B"].need_date == day(15)
    assert by_item["B"].release_date == day(11)
    assert by_item["B"].action == "buy"
    assert result.order_results[0].late_days == 0


def test_multi_level_bom_is_exploded_through_every_level():
    fg = make_item("FG", ItemKind.FINISHED, lead=2)
    sa = make_item("SA", ItemKind.SUBASSEMBLY, lead=3)
    rm = make_item("RM", ItemKind.RAW, lead=4)
    ds = make_ds(
        [fg, sa, rm],
        bom=[BomLine("FG", "SA", 2), BomLine("SA", "RM", 3)],
        orders=[order("O1", "FG", 5, day(30))],
    )
    by_item = {po.item_id: po for po in plan(ds).planned_orders}
    assert by_item["FG"].qty == 5
    assert by_item["SA"].qty == 10   # 5 FG x 2
    assert by_item["RM"].qty == 30   # 10 SA x 3
    # Dates walk backwards: FG day 28, SA day 25, RM day 21.
    assert by_item["FG"].release_date == day(28)
    assert by_item["SA"].release_date == day(25)
    assert by_item["RM"].release_date == day(21)


# ---- lateness --------------------------------------------------------------


def test_long_component_lead_time_makes_the_order_late_and_names_the_cause():
    # RM takes 30 days and we have none. FG needs 5 days after RM arrives.
    # RM can start today (day 0) and arrive day 30. FG can start day 30 and finish day 35.
    # The customer wants it day 20, so it is 15 days late. Root cause: RM.
    fg = make_item("FG", ItemKind.FINISHED, lead=5)
    rm = make_item("RM", ItemKind.RAW, lead=30)
    ds = make_ds([fg, rm], bom=[BomLine("FG", "RM", 1)], orders=[order("O1", "FG", 10, day(20))])
    (r,) = plan(ds).order_results
    assert r.ready_date == day(35)
    assert r.late_days == 15
    assert r.cause_chain == ["FG", "RM"]


def test_order_is_on_time_when_lead_times_fit():
    fg = make_item("FG", ItemKind.FINISHED, lead=5)
    rm = make_item("RM", ItemKind.RAW, lead=30)
    ds = make_ds([fg, rm], bom=[BomLine("FG", "RM", 1)], orders=[order("O1", "FG", 10, day(40))])
    (r,) = plan(ds).order_results
    assert r.late_days == 0
    assert r.cause_chain == []


def test_own_lead_time_too_long_is_the_root_cause_when_no_component_is_to_blame():
    ds = make_ds([make_item("FG", ItemKind.FINISHED, lead=10)], orders=[order("O1", "FG", 1, day(4))])
    (r,) = plan(ds).order_results
    assert r.late_days == 6
    assert r.cause_chain == ["FG"]


def test_late_component_order_delays_a_later_order_that_reuses_its_surplus():
    # RM lot 100 is ordered for O1 and arrives late; O2 draws on the surplus so is late too.
    fg = make_item("FG", ItemKind.FINISHED, lead=1)
    rm = make_item("RM", ItemKind.RAW, lead=30, lot=100)
    ds = make_ds(
        [fg, rm],
        bom=[BomLine("FG", "RM", 1)],
        orders=[order("O1", "FG", 10, day(10)), order("O2", "FG", 10, day(12))],
    )
    results = {r.order.id: r for r in plan(ds).order_results}
    assert results["O1"].late_days > 0
    assert results["O2"].late_days > 0


def test_kpis_summarise_results():
    fg = make_item("FG", ItemKind.FINISHED, lead=5)
    ds = make_ds(
        [fg],
        inventory={"FG": 10},
        orders=[order("O1", "FG", 10, day(2)), order("O2", "FG", 10, day(2))],
    )
    kpis = plan(ds).kpis()
    # Both are due day 2 and there is stock for one. O1 (first in the list) takes it and is on time.
    # O2 must be made: lead 5 from day 0 -> day 5, due day 2 -> 3 days late.
    assert kpis["orders_total"] == 2
    assert kpis["orders_late"] == 1
    assert kpis["on_time_rate"] == 0.5
    assert kpis["total_late_days"] == 3


# ---- data checks and policies ----------------------------------------------


def test_bom_loop_is_rejected():
    a = make_item("A", ItemKind.SUBASSEMBLY)
    b = make_item("B", ItemKind.SUBASSEMBLY)
    ds = make_ds([a, b], bom=[BomLine("A", "B", 1), BomLine("B", "A", 1)])
    with pytest.raises(ValueError, match="loop"):
        plan(ds)


def test_order_for_unknown_item_is_rejected():
    ds = make_ds([make_item("A", ItemKind.FINISHED)], orders=[order("O1", "ZZZ", 1, day(5))])
    with pytest.raises(ValueError, match="unknown item"):
        plan(ds)


def test_low_level_codes_put_components_below_their_parents():
    fg = make_item("FG", ItemKind.FINISHED)
    sa = make_item("SA", ItemKind.SUBASSEMBLY)
    rm = make_item("RM", ItemKind.RAW)
    # RM is used by both FG directly and via SA, so it must sit below SA (level 2, not 1).
    ds = make_ds([fg, sa, rm], bom=[BomLine("FG", "SA", 1), BomLine("FG", "RM", 1), BomLine("SA", "RM", 1)])
    assert ds.low_level_codes() == {"FG": 0, "SA": 1, "RM": 2}


def test_reorder_point_is_demand_during_lead_time_plus_safety_stock():
    # 4 units/day for 7 days = 28, plus safety stock 10 = 38.
    assert reorder_point(4.0, 7, 10) == 38
    # Fractions round up: 2.5 x 3 = 7.5 -> 8, plus 2 = 10.
    assert reorder_point(2.5, 3, 2) == 10
