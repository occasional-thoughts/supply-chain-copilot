"""Finite plant capacity in the planning engine, and the rough-cut load view.

START is Monday 4 Jan 2027. Resource R offers 8 hours a day unless a test says otherwise.
"""

from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from copilot.models import CustomerOrder, Dataset, Item, ItemKind, Resource, Supplier
from copilot.planning import plan
from copilot.planning.capacity import CapacityBook, NoCapacity, overloaded_days, rough_cut_load
from copilot.workdays import WorkCalendar

START = date(2027, 1, 4)


def day(n: int) -> date:
    return START + timedelta(days=n)


def made(item_id="A", lead=1, hours=1.0, resource="R", unit="calendar"):
    return Item(item_id, item_id, ItemKind.FINISHED, lead, 1, 0, None, "sea", unit, resource, hours)


def dataset(items, orders, resource=None, calendar=None):
    resources = {"R": resource if resource is not None else Resource("R", "Line", 8.0)}
    return Dataset(
        plan_start=START,
        suppliers={"S1": Supplier("S1", "S1", "Chennai", "India", 10)},
        items={i.id: i for i in items},
        bom=[],
        inventory={},
        customer_orders=list(orders),
        resources=resources,
        calendar=calendar,
    )


def order(due, qty, item_id="A", order_id="O1"):
    return CustomerOrder(order_id, "C", item_id, qty, due)


def test_work_that_fits_the_lead_time_adds_no_delay():
    # 16 hours = two 8-hour days (day 9 and day 10). Lead 1 day from release day 9 lands on day 10.
    result = plan(dataset([made()], [order(day(10), 16)]))
    (po,) = result.planned_orders
    assert po.hours == 16 and po.capacity_delay_days == 0
    assert po.receipt_date == day(10) and result.order_results[0].late_days == 0


def test_work_that_does_not_fit_finishes_late_and_makes_the_order_late():
    # 24 hours = three days (9, 10, 11). Lead time alone says day 10, capacity says day 11.
    result = plan(dataset([made()], [order(day(10), 24)]))
    (po,) = result.planned_orders
    assert po.capacity_delay_days == 1 and po.receipt_date == day(11)
    assert result.order_results[0].late_days == 1
    assert result.order_results[0].cause_chain == ["A"]


def test_the_more_urgent_order_gets_the_free_hours():
    # Y is due day 10 (8 hours, no lead time). X is due day 11 (16 hours, lead 1, so it wants days 10 and 11).
    # Y is booked first and takes day 10, so X gets day 11 and day 12 and finishes a day late.
    items = [made("X", lead=1), made("Y", lead=0)]
    result = plan(dataset(items, [order(day(11), 16, "X", "OX"), order(day(10), 8, "Y", "OY")]))
    by_id = {r.order.id: r for r in result.order_results}
    assert by_id["OY"].late_days == 0
    assert by_id["OX"].late_days == 1


def test_booked_hours_never_exceed_capacity_and_add_up():
    items = [made("X", lead=1), made("Y", lead=0)]
    result = plan(dataset(items, [order(day(11), 16, "X", "OX"), order(day(10), 8, "Y", "OY")]))
    assert all(hours <= 8.0 + 1e-9 for hours in result.capacity_used.values())
    assert sum(result.capacity_used.values()) == pytest.approx(24.0)


def test_a_closed_day_removes_capacity():
    # Day 9 is closed for maintenance. 16 hours starting day 9 uses days 10 and 11 instead of 9 and 10.
    resource = Resource("R", "Line", 8.0, closed_days=frozenset({day(9)}))
    result = plan(dataset([made()], [order(day(10), 16)], resource))
    (po,) = result.planned_orders
    assert po.receipt_date == day(11) and po.capacity_delay_days == 1


def test_a_resource_follows_the_dataset_calendar():
    # Due Tuesday 12 Jan, lead 0, 16 hours: starts Tuesday and fills Tuesday and Wednesday.
    result = plan(dataset([made(lead=0)], [order(day(8), 16)], calendar=WorkCalendar()))
    assert result.planned_orders[0].receipt_date == day(9)
    # Due Friday 8 Jan, lead 0, 16 hours: Friday, then the weekend is closed, so Monday 11 Jan.
    result = plan(dataset([made(lead=0)], [order(day(4), 16)], calendar=WorkCalendar()))
    assert result.planned_orders[0].receipt_date == day(7)


def test_zero_capacity_with_work_booked_is_an_error_not_an_endless_wait():
    with pytest.raises(NoCapacity, match="no free capacity"):
        plan(dataset([made()], [order(day(10), 8)], Resource("R", "Line", 0.0)))


def test_zero_capacity_is_fine_when_nothing_needs_it():
    result = plan(dataset([made()], [], Resource("R", "Line", 0.0)))
    assert result.planned_orders == [] and result.capacity_used == {}


def test_zero_demand_books_nothing():
    result = plan(dataset([made()], []))
    assert result.capacity_used == {} and result.planned_orders == []


def test_stock_covers_the_order_so_no_capacity_is_used():
    ds = dataset([made()], [order(day(10), 5)])
    ds.inventory["A"] = 10
    result = plan(ds)
    assert result.planned_orders == [] and result.capacity_used == {}


def test_an_item_without_hours_ignores_the_resource():
    result = plan(dataset([made(hours=0.0)], [order(day(10), 1000)]))
    assert result.planned_orders[0].resource_id is None and result.capacity_used == {}


def test_validation_of_capacity_data():
    with pytest.raises(ValueError, match="no resource_id"):
        plan(dataset([made(resource=None, hours=1.0)], [order(day(10), 1)]))
    with pytest.raises(ValueError, match="unknown resource"):
        plan(dataset([made(resource="ZZ")], [order(day(10), 1)]))
    with pytest.raises(ValueError, match="negative"):
        plan(dataset([made(hours=-1.0)], [order(day(10), 1)]))
    with pytest.raises(ValueError, match="hours_per_day"):
        plan(dataset([made()], [order(day(10), 1)], Resource("R", "Line", -1.0)))
    raw = Item("R1", "R1", ItemKind.RAW, 5, 1, 0, "S1", "sea", "calendar", "R", 1.0)
    with pytest.raises(ValueError, match="bought item"):
        plan(dataset([raw], []))


def test_a_dataset_without_resources_plans_exactly_as_before():
    ds = dataset([made(resource=None, hours=0.0)], [order(day(10), 1000)])
    ds.resources.clear()
    result = plan(ds)
    assert result.planned_orders[0].capacity_book is None and result.capacity_used == {}


def test_a_booking_that_spans_days_fills_each_day_in_turn():
    ds = dataset([made()], [])
    book = CapacityBook(ds)
    assert book.allocate("R", day(0), 20) == day(2)          # 8 + 8 + 4
    assert book.used[("R", day(2))] == pytest.approx(4.0)
    assert book.allocate("R", day(0), 4) == day(2)           # fills the rest of day 2
    assert book.allocate("R", day(0), 1) == day(3)


# ---- rough-cut load ------------------------------------------------------------------------------------------------


def test_rough_cut_load_shows_overload_that_the_schedule_hides():
    # Two orders of 16 hours, lead 2, both released on day 8: each spreads 8 hours a day over days 8 and 9.
    ds = dataset([made(lead=2)], [order(day(10), 16, order_id="O1"), order(day(10), 16, order_id="O2")])
    result = plan(ds)
    loads = rough_cut_load(ds, result.planned_orders)
    assert [(entry.day, entry.load_hours, entry.capacity_hours) for entry in loads] == [(day(8), 16.0, 8.0), (day(9), 16.0, 8.0)]
    assert [entry.overload_hours for entry in overloaded_days(loads)] == [8.0, 8.0]


def test_rough_cut_load_is_empty_without_work():
    ds = dataset([made()], [])
    assert rough_cut_load(ds, plan(ds).planned_orders) == []


# ---- properties ----------------------------------------------------------------------------------------------------


@given(
    capacity=st.sampled_from([4.0, 8.0, 10.0]),
    jobs=st.lists(st.tuples(st.integers(1, 40), st.integers(0, 30)), min_size=1, max_size=8),
    lead=st.integers(0, 5),
)
@settings(max_examples=120, deadline=None)
def test_schedule_respects_capacity_conserves_hours_and_never_finishes_before_it_starts(capacity, jobs, lead):
    orders = [order(day(due), qty, order_id=f"O{i}") for i, (qty, due) in enumerate(jobs)]
    result = plan(dataset([made(lead=lead)], orders, Resource("R", "Line", capacity)))
    assert all(hours <= capacity + 1e-9 for hours in result.capacity_used.values())
    assert sum(result.capacity_used.values()) == pytest.approx(sum(po.hours for po in result.planned_orders))
    for po in result.planned_orders:
        assert po.receipt_date >= po.start_date
        assert po.receipt_date >= po.start_date + timedelta(days=lead)
