"""The opt-in week 2 features on the synthetic dataset: version 1 numbers must not move, and the layers must behave."""

import pytest

from copilot.data import generate_dataset
from copilot.data.week2_features import with_alternate_suppliers, with_capacity, with_working_days
from copilot.models import ItemKind
from copilot.planning import plan
from copilot.planning.buildearlier import apply_proposal, check_proposal, propose_build_earlier
from copilot.scenarios.changes import PortClosure


@pytest.fixture(scope="module")
def v1():
    return generate_dataset(seed=42)


def test_version_1_numbers_have_not_moved(v1):
    assert plan(v1).kpis()["orders_late"] == 40
    for days, late in ((10, 43), (20, 115), (30, 222)):
        assert plan(PortClosure("Chennai", v1.plan_start, days).apply(v1)).kpis()["orders_late"] == late


def test_version_1_dataset_has_none_of_the_new_features(v1):
    assert v1.calendar is None and v1.resources == {}
    assert all(i.lead_time_unit == "calendar" and i.resource_id is None and i.alternate_supplier_id is None for i in v1.items.values())


def test_working_days_apply_to_made_items_only(v1):
    wd = with_working_days(v1)
    assert wd.calendar is not None
    for item in wd.items.values():
        assert item.lead_time_unit == ("calendar" if item.kind is ItemKind.RAW else "working")
    assert plan(wd).kpis()["orders_late"] > plan(v1).kpis()["orders_late"]  # same lead times, fewer days to work with


def test_capacity_sizing_is_inverse_to_utilisation(v1):
    wd = with_working_days(v1)
    loose, tight = with_capacity(wd, 0.6), with_capacity(wd, 0.95)
    assert loose.resources["LINE-FG"].hours_per_day > tight.resources["LINE-FG"].hours_per_day
    with pytest.raises(ValueError):
        with_capacity(wd, 0)


def test_generous_capacity_changes_nothing_and_tight_capacity_delays_orders(v1):
    wd = with_working_days(v1)
    base = plan(wd).kpis()
    assert plan(with_capacity(wd, 0.6)).kpis()["orders_late"] == base["orders_late"]
    tight = plan(with_capacity(wd, 0.95))
    assert tight.kpis()["orders_late"] > base["orders_late"]
    assert any(po.capacity_delay_days > 0 for po in tight.planned_orders)
    assert all(hours <= with_capacity(wd, 0.95).resources[res].hours_per_day + 1e-9 for (res, _), hours in tight.capacity_used.items())


def test_build_earlier_removes_capacity_delay_and_the_gain_is_measured_by_the_engine(v1):
    tight = with_capacity(with_working_days(v1), 0.95)
    proposal = propose_build_earlier(tight)
    check = check_proposal(tight, proposal)
    assert proposal.shifts and proposal.overrides
    assert check.before["capacity_delay_days"] > 0 and check.after["capacity_delay_days"] == 0
    assert check.improved and check.after["orders_late"] < check.before["orders_late"]
    assert tight.item_overrides == []  # the input is untouched
    assert len(apply_proposal(tight, proposal).item_overrides) == len(proposal.overrides)


def test_alternates_go_only_to_items_through_the_named_port(v1):
    alt = with_alternate_suppliers(v1)
    with_alt = [i for i in alt.items.values() if i.alternate_supplier_id]
    assert with_alt
    for item in with_alt:
        assert alt.suppliers[item.supplier_id].port == "Chennai"
        assert alt.suppliers[item.alternate_supplier_id].port != "Chennai"
        assert item.alternate_lead_time_days == alt.suppliers[item.alternate_supplier_id].lead_time_days + 3
    with pytest.raises(ValueError, match="no supplier outside"):
        with_alternate_suppliers(v1, ports=tuple({s.port for s in v1.suppliers.values()}))


def test_alternates_help_in_a_long_closure(v1):
    alt = with_alternate_suppliers(v1)
    closure = PortClosure("Chennai", v1.plan_start, 30)
    assert plan(closure.apply(alt)).kpis()["orders_late"] < plan(closure.apply(v1)).kpis()["orders_late"]
