"""Compare scenarios side by side."""

from __future__ import annotations

from dataclasses import dataclass

from copilot.scenarios.store import ScenarioStore


@dataclass
class ScenarioReport:
    scenario_id: str | None   # None = the baseline
    name: str
    kpis: dict[str, float | int]
    on_time_rate_delta: float   # versus the reference, in percentage points of orders
    late_orders_delta: int
    newly_late: list[str]       # customer orders late here but not in the reference
    recovered: list[str]        # customer orders late in the reference but on time here
    extra_cost: float           # cost units, from the changes in this scenario's chain


def compare(
    store: ScenarioStore,
    scenario_ids: list[str],
    against: str | None = None,
) -> list[ScenarioReport]:
    """One row for the reference (baseline by default) and one for each scenario."""
    reference_plan = store.plan_of(against)
    reference_late = {r.order.id for r in reference_plan.late_orders()}
    reference_name = "Baseline" if against is None else store.get(against).name
    reference_kpis = reference_plan.kpis()

    rows = [
        ScenarioReport(against, reference_name, reference_kpis, 0.0, 0, [], [], _cost(store, against))
    ]
    for scenario_id in scenario_ids:
        result = store.plan_of(scenario_id)
        late = {r.order.id for r in result.late_orders()}
        kpis = result.kpis()
        rows.append(
            ScenarioReport(
                scenario_id,
                store.get(scenario_id).name,
                kpis,
                100 * (kpis["on_time_rate"] - reference_kpis["on_time_rate"]),
                int(kpis["orders_late"]) - int(reference_kpis["orders_late"]),
                sorted(late - reference_late),
                sorted(reference_late - late),
                _cost(store, scenario_id),
            )
        )
    return rows


def _cost(store: ScenarioStore, scenario_id: str | None) -> float:
    """Total extra cost of every change that applies to a scenario, from its chain."""
    if scenario_id is None:
        return 0.0
    ds = store.baseline
    result = store.plan_of(scenario_id)
    total = 0.0
    for scenario in store.chain(scenario_id):
        if scenario.status == "committed":
            continue
        for change in scenario.changes:
            total += change.cost(ds, result)
            ds = change.apply(ds)
    return total


def format_report(rows: list[ScenarioReport]) -> str:
    header = f"{'scenario':46s} {'on time':>8s} {'late':>6s} {'vs ref':>7s} {'cost':>10s}"
    lines = [header, "-" * len(header)]
    for row in rows:
        late = int(row.kpis["orders_late"])
        lines.append(
            f"{row.name[:46]:46s} {100 * row.kpis['on_time_rate']:7.1f}% {late:6d} "
            f"{row.late_orders_delta:+7d} {row.extra_cost:10,.0f}"
        )
    return "\n".join(lines)
