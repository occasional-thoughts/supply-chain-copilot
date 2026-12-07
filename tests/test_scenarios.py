"""Tests for scenario branching, the approval gate, comparison and proposed fixes."""

import copy
from datetime import date, timedelta

import pytest

from copilot.data import generate_dataset
from copilot.scenarios import (
    AddStock,
    AirFreight,
    ExpediteReceipt,
    PortClosure,
    ScenarioStore,
    SetLeadTime,
    SwitchSupplier,
    change_from_dict,
    compare,
    propose_fixes,
    root_cause_items,
)


@pytest.fixture(scope="module")
def base_dataset():
    return generate_dataset(seed=42)


@pytest.fixture
def store(base_dataset):
    return ScenarioStore(copy.deepcopy(base_dataset))


def closure(store, days=20):
    return PortClosure("Chennai", store.baseline.plan_start, days)


# ---- the baseline is protected ---------------------------------------------


def test_creating_and_planning_scenarios_never_changes_the_baseline(store):
    before = copy.deepcopy(store.baseline)
    baseline_kpis = store.plan_of(None).kpis()

    sc = store.create("closure", [closure(store)])
    store.create("child", [SetLeadTime("RM-001", 3)], parent_id=sc.id)
    store.plan_of(sc.id)
    compare(store, [sc.id])

    assert store.baseline == before
    assert store.baseline_version == 1
    assert store.plan_of(None).kpis() == baseline_kpis


def test_a_closure_scenario_makes_the_plan_worse_than_baseline(store):
    sc = store.create("closure", [closure(store)])
    base, disrupted = store.plan_of(None).kpis(), store.plan_of(sc.id).kpis()
    assert disrupted["orders_late"] > base["orders_late"]


def test_a_child_scenario_inherits_its_parents_changes(store):
    parent = store.create("closure", [closure(store)])
    child = store.create("fix", [SetLeadTime("RM-001", 3)], parent_id=parent.id)
    ds = store.materialize(child.id)
    assert len(ds.blockages) == 1                    # from the parent
    assert ds.items["RM-001"].lead_time_days == 3    # from the child
    assert store.materialize(parent.id).items["RM-001"].lead_time_days != 3  # parent unaffected


def test_a_bad_change_is_rejected_and_nothing_is_stored(store):
    with pytest.raises(ValueError, match="no supplier ships through"):
        store.create("bad", [PortClosure("Atlantis", store.baseline.plan_start, 5)])
    assert store.list() == []


def test_adding_a_bad_change_rolls_back(store):
    sc = store.create("ok", [SetLeadTime("RM-001", 3)])
    with pytest.raises(ValueError):
        store.add_changes(sc.id, [SetLeadTime("DOES-NOT-EXIST", 3)])
    assert len(store.get(sc.id).changes) == 1


def test_unknown_scenario_raises(store):
    with pytest.raises(KeyError):
        store.get("SC-999")


# ---- the approval gate -----------------------------------------------------


@pytest.mark.parametrize("approver", ["", "   ", None])
def test_commit_needs_a_named_approver(store, approver):
    sc = store.create("closure", [closure(store)])
    before = copy.deepcopy(store.baseline)
    with pytest.raises(PermissionError):
        store.commit(sc.id, approver)
    assert store.baseline == before
    assert store.get(sc.id).status == "draft"


def test_commit_makes_the_scenario_the_new_baseline(store):
    sc = store.create("lead time", [SetLeadTime("RM-001", 3)])
    new_kpis = store.plan_of(sc.id).kpis()
    store.commit(sc.id, approved_by="Priya (planner)")

    assert store.baseline.items["RM-001"].lead_time_days == 3
    assert store.baseline_version == 2
    assert store.get(sc.id).status == "committed"
    assert store.plan_of(None).kpis() == new_kpis
    assert store.events[-1]["event"] == "committed" and store.events[-1]["by"] == "Priya (planner)"


def test_committing_a_child_also_commits_the_parents_it_depends_on(store):
    parent = store.create("closure", [closure(store)])
    child = store.create("fix", [SetLeadTime("RM-001", 3)], parent_id=parent.id)
    store.commit(child.id, approved_by="Priya")
    assert store.get(parent.id).status == "committed" and store.get(child.id).status == "committed"
    assert len(store.baseline.blockages) == 1 and store.baseline.items["RM-001"].lead_time_days == 3


def test_other_scenarios_keep_their_results_after_a_commit(store):
    a = store.create("closure", [closure(store)])
    b = store.create("fix", [SetLeadTime("RM-002", 4)], parent_id=a.id)
    c = store.create("independent", [SetLeadTime("RM-003", 4)])
    before_b = store.plan_of(b.id).kpis()
    before_c_late = store.plan_of(c.id).kpis()["orders_late"]

    store.commit(a.id, approved_by="Priya")

    assert store.get(b.id).parent_id is None          # re-parented onto the new baseline
    assert store.plan_of(b.id).kpis() == before_b     # same dataset as before, so same plan
    # c was an independent diff; it now sits on top of the committed closure, so it can differ.
    assert store.plan_of(c.id).kpis()["orders_late"] >= before_c_late


def test_committed_scenarios_cannot_be_edited_branched_from_or_recommitted(store):
    sc = store.create("lead time", [SetLeadTime("RM-001", 3)])
    store.commit(sc.id, approved_by="Priya")
    with pytest.raises(ValueError):
        store.add_changes(sc.id, [AddStock("RM-001", 5)])
    with pytest.raises(ValueError):
        store.create("child", parent_id=sc.id)
    with pytest.raises(ValueError):
        store.commit(sc.id, approved_by="Priya")


# ---- the changes -----------------------------------------------------------


def test_changes_return_new_datasets_and_leave_the_original_alone(base_dataset):
    before = copy.deepcopy(base_dataset)
    start = base_dataset.plan_start
    changes = [
        PortClosure("Chennai", start, 5),
        SetLeadTime("RM-001", 2),
        AddStock("RM-001", 100),
        AirFreight(("RM-002",), 5, 4.0, start, start),
        SwitchSupplier("RM-003", "SUP-04", 11, 2.5, start, start),
    ]
    for change in changes:
        new = change.apply(base_dataset)
        assert new is not base_dataset
    assert base_dataset == before


def test_add_stock_raises_the_inventory(base_dataset):
    new = AddStock("RM-001", 100).apply(base_dataset)
    assert new.inventory["RM-001"] == base_dataset.inventory["RM-001"] + 100


def test_expediting_a_receipt_must_move_it_earlier(base_dataset):
    receipt = base_dataset.scheduled_receipts[0]
    earlier = ExpediteReceipt(receipt.id, receipt.due_date.replace(year=2026), 1.0)
    assert any(r.due_date.year == 2026 for r in earlier.apply(base_dataset).scheduled_receipts)
    with pytest.raises(ValueError, match="earlier"):
        ExpediteReceipt(receipt.id, receipt.due_date, 1.0).apply(base_dataset)
    with pytest.raises(ValueError, match="unknown receipt"):
        ExpediteReceipt("RCPT-NOPE", date(2027, 1, 1), 1.0).apply(base_dataset)


def test_air_freight_and_supplier_switch_only_work_on_raw_materials(base_dataset):
    start = base_dataset.plan_start
    with pytest.raises(ValueError, match="not a raw material"):
        AirFreight(("FG-001",), 5, 4.0, start, start).apply(base_dataset)
    with pytest.raises(ValueError, match="unknown supplier"):
        SwitchSupplier("RM-001", "SUP-99", 5, 1.0, start, start).apply(base_dataset)


def test_every_change_survives_a_round_trip_through_a_dict():
    d = date(2027, 1, 4)
    changes = [
        PortClosure("Chennai", d, 10),
        SetLeadTime("RM-001", 3, 1.5),
        AirFreight(("RM-001", "RM-002"), 5, 4.0, d, d),
        SwitchSupplier("RM-003", "SUP-04", 11, 2.5, d, d),
        AddStock("RM-001", 50),
        ExpediteReceipt("RCPT-0001", d, 1.0),
    ]
    for change in changes:
        assert change_from_dict(change.to_dict()) == change


def test_unknown_change_type_is_rejected():
    with pytest.raises(ValueError, match="unknown change type"):
        change_from_dict({"type": "DeleteEverything"})


# ---- comparing and costing -------------------------------------------------


def test_compare_puts_the_reference_first_and_reports_what_changed(store):
    sc = store.create("closure", [closure(store)])
    base_row, row = compare(store, [sc.id])
    assert base_row.name == "Baseline" and base_row.late_orders_delta == 0
    assert row.late_orders_delta == row.kpis["orders_late"] - base_row.kpis["orders_late"]
    assert row.late_orders_delta > 0
    assert len(row.newly_late) > 0
    assert row.on_time_rate_delta < 0


def test_compare_can_measure_against_another_scenario(store):
    disrupted = store.create("closure", [closure(store)])
    fix = store.create("lead time", [SetLeadTime("RM-001", 2)], parent_id=disrupted.id)
    reference_row, fix_row = compare(store, [fix.id], against=disrupted.id)
    assert reference_row.name == "closure"
    assert fix_row.late_orders_delta == (
        fix_row.kpis["orders_late"] - reference_row.kpis["orders_late"]
    )


def test_air_freight_cost_is_premium_times_units_bought_inside_its_window(store):
    start = store.baseline.plan_start
    disrupted = store.create("closure", [closure(store, 10)])
    items = tuple(item_id for item_id, _ in root_cause_items(store, disrupted.id, top_n=3))
    assert items, "the closure should have made some orders later"

    change = AirFreight(items, 5, 4.0, start, start + timedelta(days=9))
    fix = store.create("air", [change], parent_id=disrupted.id)
    result = store.plan_of(fix.id)
    expected_units = sum(
        po.qty
        for po in result.planned_orders
        if po.item_id in items and po.action == "buy" and start <= po.need_date <= start + timedelta(days=9)
    )
    _, row = compare(store, [fix.id], against=disrupted.id)
    assert row.extra_cost == pytest.approx(4.0 * expected_units)
    assert expected_units > 0


# ---- proposed fixes --------------------------------------------------------


def test_no_fixes_are_proposed_when_nothing_got_worse(store):
    sc = store.create("no change at all", [])
    assert propose_fixes(store, sc.id) == []


def test_fixes_for_a_closure_target_only_what_the_closure_broke(store):
    disrupted = store.create("closure", [closure(store, 20)])
    fixes = propose_fixes(store, disrupted.id)
    assert fixes, "a 20-day closure should produce at least one proposal"
    air = fixes[0].changes[0]
    ds = store.materialize(disrupted.id)
    blocked = {sid for b in ds.blockages for sid in b.supplier_ids}
    for item_id in air.item_ids:
        assert ds.items[item_id].supplier_id in blocked  # only Chennai-sourced items


def test_air_freight_proposal_reduces_late_orders_versus_doing_nothing(store):
    disrupted = store.create("closure", [closure(store, 20)])
    fixes = propose_fixes(store, disrupted.id)
    fix_scenario = store.create(fixes[0].name, fixes[0].changes, parent_id=disrupted.id)
    assert store.plan_of(fix_scenario.id).kpis()["orders_late"] < store.plan_of(disrupted.id).kpis()["orders_late"]
