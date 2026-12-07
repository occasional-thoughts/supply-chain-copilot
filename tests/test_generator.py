"""Tests for the synthetic data generator and the baseline plan on it."""

from collections import Counter
from dataclasses import replace

from copilot.data import generate_dataset
from copilot.models import ItemKind
from copilot.planning import plan


def test_dataset_has_200_items_in_the_expected_mix():
    ds = generate_dataset(seed=42)
    kinds = Counter(item.kind for item in ds.items.values())
    assert len(ds.items) == 200
    assert kinds[ItemKind.FINISHED] == 40
    assert kinds[ItemKind.SUBASSEMBLY] == 40
    assert kinds[ItemKind.RAW] == 120


def test_same_seed_gives_identical_data_and_different_seed_does_not():
    a = generate_dataset(seed=1)
    b = generate_dataset(seed=1)
    c = generate_dataset(seed=2)
    assert a.customer_orders == b.customer_orders
    assert a.inventory == b.inventory
    assert a.customer_orders != c.customer_orders


def test_every_raw_material_has_a_supplier_and_nothing_else_does():
    ds = generate_dataset(seed=42)
    for item in ds.items.values():
        assert (item.supplier_id is not None) == (item.kind is ItemKind.RAW)


def test_nothing_is_orphaned_in_the_bom():
    ds = generate_dataset(seed=42)
    used = {line.component_id for line in ds.bom}
    for item in ds.items.values():
        if item.kind is not ItemKind.FINISHED:
            assert item.id in used


def test_baseline_plan_is_healthy_on_the_default_seed():
    result = plan(generate_dataset(seed=42))
    # Baseline should be mostly on time, otherwise a disruption would be hard to see.
    assert result.kpis()["on_time_rate"] >= 0.95


def test_a_ten_day_chennai_delay_makes_the_plan_worse():
    ds = generate_dataset(seed=42)
    baseline = plan(ds).kpis()

    chennai = {s.id for s in ds.suppliers.values() if s.port == "Chennai"}
    delayed_items = {
        item_id: replace(item, lead_time_days=item.lead_time_days + 10)
        if item.supplier_id in chennai
        else item
        for item_id, item in ds.items.items()
    }
    disrupted = plan(replace(ds, items=delayed_items)).kpis()

    assert disrupted["orders_late"] > baseline["orders_late"]
    assert disrupted["on_time_rate"] < baseline["on_time_rate"]
