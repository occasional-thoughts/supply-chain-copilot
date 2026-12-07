"""The 'build earlier' linear program, checked by re-planning with the real engine."""

from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from copilot.models import CustomerOrder, Dataset, Item, ItemKind, Resource, Supplier
from copilot.planning import plan
from copilot.planning.buildearlier import apply_proposal, check_proposal, propose_build_earlier

START = date(2027, 1, 4)


def day(n: int) -> date:
    return START + timedelta(days=n)


def dataset(orders, capacity=8.0, lead=1, closed=frozenset()):
    item = Item("A", "A", ItemKind.FINISHED, lead, 1, 0, None, "sea", "calendar", "R", 1.0)
    return Dataset(
        plan_start=START,
        suppliers={"S1": Supplier("S1", "S1", "Chennai", "India", 10)},
        items={"A": item},
        bom=[],
        inventory={},
        customer_orders=[CustomerOrder(f"O{i}", "C", "A", qty, day(due)) for i, (qty, due) in enumerate(orders)],
        resources={"R": Resource("R", "Line", capacity, closed)},
    )


def test_one_late_order_is_fixed_by_starting_earlier():
    ds = dataset([(24, 10)])  # three days of work due day 10, lead 1: finishes day 11 as planned
    assert plan(ds).order_results[0].late_days == 1
    proposal = propose_build_earlier(ds)
    (shift,) = proposal.shifts
    assert shift.current_start == day(9) and shift.proposed_start == day(8)
    (override,) = proposal.overrides
    assert override.lead_time_days == 2 and override.start == override.end == day(10)
    check = check_proposal(ds, proposal)
    assert check.before["orders_late"] == 1 and check.after["orders_late"] == 0
    assert check.improved and check.late_orders_removed == 1


def test_two_orders_competing_for_the_same_days_are_both_fixed():
    ds = dataset([(16, 10), (16, 10)])
    assert plan(ds).kpis()["total_late_days"] > 0
    proposal = propose_build_earlier(ds)
    check = check_proposal(ds, proposal)
    assert check.after["orders_late"] == 0
    assert proposal.unscheduled_hours == 0


def test_nothing_is_proposed_when_nothing_is_overloaded():
    ds = dataset([(8, 10)])
    proposal = propose_build_earlier(ds)
    assert proposal.shifts == [] and proposal.overrides == [] and "nothing to move" in proposal.note
    assert apply_proposal(ds, proposal).item_overrides == []


def test_nothing_is_proposed_when_no_order_uses_a_work_centre():
    ds = dataset([])
    assert propose_build_earlier(ds).note == "no order uses a work centre"


def test_work_that_cannot_fit_before_the_deadline_is_reported_not_hidden():
    # 100 hours due on day 2: only days 0 to 2 are available (24 hours). 76 hours cannot be built in time.
    ds = dataset([(100, 2)])
    proposal = propose_build_earlier(ds)
    assert proposal.unscheduled_hours == pytest.approx(76.0)
    check = check_proposal(ds, proposal)
    assert check.after["orders_late"] == 1  # still late, and the check says so


def test_a_closed_day_is_not_used_by_the_program():
    ds = dataset([(24, 10)], closed=frozenset({day(8)}))
    proposal = propose_build_earlier(ds)
    for shift in proposal.shifts:
        assert shift.proposed_start != day(8)
    assert check_proposal(ds, proposal).after["orders_late"] == 0


def test_the_input_dataset_is_not_changed():
    ds = dataset([(24, 10)])
    proposal = propose_build_earlier(ds)
    apply_proposal(ds, proposal)
    assert ds.item_overrides == []


@given(jobs=st.lists(st.tuples(st.integers(1, 30), st.integers(3, 25)), min_size=1, max_size=6))
@settings(max_examples=80, deadline=None)
def test_for_a_single_work_centre_with_no_components_the_proposal_never_makes_things_worse(jobs):
    ds = dataset(jobs)
    check = check_proposal(ds, propose_build_earlier(ds))
    assert check.after["orders_late"] <= check.before["orders_late"]
    assert check.after["total_late_days"] <= check.before["total_late_days"]
