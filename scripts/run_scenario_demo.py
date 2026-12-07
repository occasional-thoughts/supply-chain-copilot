"""The demo in miniature: "Chennai port is closed for 10 days".

Run from the project folder:
    .venv/bin/python scripts/run_scenario_demo.py

All data and costs are synthetic.
"""

from datetime import timedelta

from copilot.data import generate_dataset
from copilot.scenarios import (
    PortClosure,
    ScenarioStore,
    compare,
    format_report,
    propose_fixes,
    root_cause_items,
)


def main() -> None:
    store = ScenarioStore(generate_dataset(seed=42))
    start = store.baseline.plan_start

    disrupted = store.create(
        "Chennai port closed for 10 days", [PortClosure("Chennai", start, 10)], by="demo"
    )
    print("1. Baseline vs the disruption")
    print(format_report(compare(store, [disrupted.id])))

    print("\n2. Raw materials behind the orders the closure made later")
    ds = store.materialize(disrupted.id)
    for item_id, n in root_cause_items(store, disrupted.id, top_n=5):
        print(f"   {item_id}  via {ds.items[item_id].supplier_id}  made {n} orders later")

    print("\n3. Proposed fixes, each branching off the disruption")
    fix_ids = []
    for fix in propose_fixes(store, disrupted.id):
        scenario = store.create(fix.name, fix.changes, parent_id=disrupted.id, by="demo")
        fix_ids.append(scenario.id)
        print(f"   {fix.name}\n     {fix.rationale}")

    print("\n4. Side by side, measured against the disrupted plan")
    print(format_report(compare(store, fix_ids, against=disrupted.id)))
    print(f"\nBaseline version is still {store.baseline_version}: nothing is committed without approval.")

    print("\n5. How the damage depends on the closure (compare with the baseline above)")
    print("   closure length, starting on day 0:")
    for days in (10, 20, 30, 45):
        sc = store.create(f"{days} days", [PortClosure("Chennai", start, days)], by="demo")
        k = store.plan_of(sc.id).kpis()
        print(f"     {days:3d} days: {k['orders_late']:4d} late orders, {100 * k['on_time_rate']:.1f}% on time")
    print("   a 10-day closure, by start day:")
    for offset in (0, 14, 28):
        sc = store.create(f"day {offset}", [PortClosure("Chennai", start + timedelta(days=offset), 10)], by="demo")
        k = store.plan_of(sc.id).kpis()
        print(f"     day {offset:2d}: {k['orders_late']:4d} late orders, {100 * k['on_time_rate']:.1f}% on time")


if __name__ == "__main__":
    main()
