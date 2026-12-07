"""Working-day lead times in the planning engine.

Hand-worked dates. START is Monday 4 Jan 2027, so day(4) is Friday 8 Jan, day(5) Saturday 9 Jan, day(14) Monday 18 Jan.
"""

from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from copilot.models import BomLine, CustomerOrder, Dataset, Item, ItemKind, Supplier
from copilot.planning import plan
from copilot.workdays import WorkCalendar

START = date(2027, 1, 4)


def day(n: int) -> date:
    return START + timedelta(days=n)


def finished(lead, unit="working", item_id="A"):
    return Item(item_id, item_id, ItemKind.FINISHED, lead, 1, 0, None, "sea", unit)


def dataset(items, orders, calendar=None, bom=()):
    return Dataset(
        plan_start=START,
        suppliers={"S1": Supplier("S1", "S1", "Chennai", "India", 10)},
        items={i.id: i for i in items},
        bom=list(bom),
        inventory={},
        customer_orders=list(orders),
        calendar=calendar,
    )


def order(due, qty=10, item_id="A"):
    return CustomerOrder("O1", "C", item_id, qty, due)


def test_the_same_lead_time_takes_longer_when_counted_in_working_days():
    # Due Friday 8 Jan, lead 5. Calendar days: release Sun 3 Jan, already past, so start today and arrive Sat 9 Jan = 1 day late.
    calendar_days = plan(dataset([finished(5, "calendar")], [order(day(4))], WorkCalendar()))
    assert calendar_days.order_results[0].late_days == 1
    # Working days: start Mon 4 Jan, 5 working days later is Mon 11 Jan = 3 days late.
    working = plan(dataset([finished(5, "working")], [order(day(4))], WorkCalendar()))
    assert working.planned_orders[0].start_date == date(2027, 1, 4)
    assert working.planned_orders[0].receipt_date == date(2027, 1, 11)
    assert working.order_results[0].late_days == 3


def test_release_date_skips_the_weekend():
    # Due Friday 22 Jan, lead 5 working days: release the Friday before (15 Jan), arrive Friday 22 Jan, on time.
    result = plan(dataset([finished(5)], [order(day(18))], WorkCalendar()))
    (po,) = result.planned_orders
    assert po.release_date == date(2027, 1, 15) and po.receipt_date == date(2027, 1, 22)
    assert result.order_results[0].late_days == 0


def test_a_holiday_on_the_due_date_moves_the_release_back():
    # Due Monday 18 Jan, which is a holiday: must be ready Friday 15 Jan. Lead 2 working days: release Wed 13 Jan.
    cal = WorkCalendar(holidays=frozenset({date(2027, 1, 18)}))
    result = plan(dataset([finished(2)], [order(day(14))], cal))
    (po,) = result.planned_orders
    assert po.release_date == date(2027, 1, 13) and po.receipt_date == date(2027, 1, 15)
    assert result.order_results[0].late_days == 0


def test_a_holiday_inside_the_lead_time_pushes_the_release_earlier():
    no_holiday = plan(dataset([finished(3)], [order(day(18))], WorkCalendar()))
    holiday = plan(dataset([finished(3)], [order(day(18))], WorkCalendar(holidays=frozenset({date(2027, 1, 20)}))))
    assert no_holiday.planned_orders[0].release_date == date(2027, 1, 19)
    assert holiday.planned_orders[0].release_date == date(2027, 1, 18)  # one working day less in the window
    assert holiday.order_results[0].late_days == 0


def test_a_component_arriving_on_a_weekend_delays_the_start_to_monday():
    # A (2 working days) needs R. A due Mon 11 Jan so release is Thu 7 Jan, when R is needed. R takes 5 calendar days
    # and can only start today (Mon 4 Jan), so it lands Sat 9 Jan. Work on A starts Mon 11 Jan, arrives Wed 13 Jan: 2 days late.
    raw = Item("R", "R", ItemKind.RAW, 5, 1, 0, "S1")
    ds = dataset(
        [finished(2), raw],
        [order(day(7))],
        WorkCalendar(),
        bom=[BomLine("A", "R", 1)],
    )
    result = plan(ds)
    po = next(p for p in result.planned_orders if p.item_id == "A")
    assert next(p for p in result.planned_orders if p.item_id == "R").receipt_date == date(2027, 1, 9)
    assert po.release_date == date(2027, 1, 7)
    assert po.start_date == date(2027, 1, 11) and po.receipt_date == date(2027, 1, 13)
    assert result.order_results[0].late_days == 2


def test_zero_working_day_lead_time_is_ready_the_working_day_before_a_weekend_due_date():
    result = plan(dataset([finished(0)], [order(day(12))], WorkCalendar()))  # due Sat 16 Jan
    (po,) = result.planned_orders
    assert po.release_date == date(2027, 1, 15) and po.receipt_date == date(2027, 1, 15)


def test_items_in_calendar_days_ignore_the_calendar():
    with_calendar = plan(dataset([finished(5, "calendar")], [order(day(18))], WorkCalendar(holidays=frozenset({day(14)}))))
    without = plan(dataset([finished(5, "calendar")], [order(day(18))]))
    assert with_calendar.planned_orders[0].release_date == without.planned_orders[0].release_date == day(13)


def test_zero_demand_plans_nothing():
    result = plan(dataset([finished(5)], [], WorkCalendar()))
    assert result.planned_orders == [] and result.order_results == []


def test_a_working_day_item_without_a_calendar_is_refused():
    with pytest.raises(ValueError, match="needs a calendar"):
        plan(dataset([finished(5, "working")], [order(day(18))], None))


def test_an_unknown_lead_time_unit_is_refused():
    with pytest.raises(ValueError, match="lead_time_unit"):
        plan(dataset([finished(5, "fortnights")], [order(day(18))], WorkCalendar()))


def test_defaults_are_unchanged():
    assert Item("A", "A", ItemKind.FINISHED, 5, 1, 0).lead_time_unit == "calendar"
    assert Dataset(START, {}, {}, [], {}, []).calendar is None


# ---- properties ----------------------------------------------------------------------------------------------------


@given(
    lead=st.integers(0, 20),
    due_offset=st.integers(0, 120),
    weekend=st.frozensets(st.integers(0, 6), max_size=5),
    holiday_offsets=st.frozensets(st.integers(0, 200), max_size=15),
)
@settings(max_examples=200, deadline=None)
def test_an_order_is_on_time_exactly_when_its_release_day_is_not_in_the_past(lead, due_offset, weekend, holiday_offsets):
    """On any calendar: late if and only if the release working day falls before the first working day on or after today."""
    cal = WorkCalendar(weekend=weekend, holidays=frozenset(day(o) for o in holiday_offsets))
    result = plan(dataset([finished(lead)], [order(day(due_offset))], cal))
    (po,) = result.planned_orders
    release = cal.subtract_working_days(cal.ready_by(day(due_offset)), lead)
    assert po.release_date == release
    assert cal.is_working(po.start_date) and po.start_date >= max(release, START)
    assert (result.order_results[0].late_days == 0) == (release >= cal.start_on(START))
    if release >= cal.start_on(START):
        assert po.receipt_date <= day(due_offset)


@given(lead=st.integers(1, 30), due_offset=st.integers(0, 30))
@settings(max_examples=150, deadline=None)
def test_when_both_must_start_today_working_days_never_arrive_before_calendar_days(lead, due_offset):
    """Starting on a Monday with no time to spare, N working days always take at least N calendar days."""
    if due_offset >= lead:
        return  # there is slack, so the release date is in the future and the comparison is not about the start
    cal = WorkCalendar()
    a = plan(dataset([finished(lead, "calendar")], [order(day(due_offset))], cal)).order_results[0].ready_date
    b = plan(dataset([finished(lead, "working")], [order(day(due_offset))], cal)).order_results[0].ready_date
    assert a == START + timedelta(days=lead)
    assert b >= a
