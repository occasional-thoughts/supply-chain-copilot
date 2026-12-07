"""Ground truth for the evals: the right answers, computed WITHOUT the agent.

Everything here calls the planning engine directly. If the agent says a 20-day
Chennai closure makes 115 orders late, this module is how we know whether 115
is right, so a mistake in the agent can never hide in its own numbers.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from functools import lru_cache

from copilot.data import generate_dataset
from copilot.models import Dataset
from copilot.planning import PlanResult, plan
from copilot.agent.grounding import numbers_in
from copilot.agent.tools import cost_units
from copilot.scenarios import PortClosure, ScenarioStore, compare, propose_fixes
from copilot.scenarios.changes import AirFreight, SwitchSupplier

SEED = 42


@lru_cache(maxsize=1)
def dataset() -> Dataset:
    """The dataset every eval run starts from. Never modified."""
    return generate_dataset(seed=SEED)


@lru_cache(maxsize=1)
def baseline_plan() -> PlanResult:
    return plan(dataset())


@lru_cache(maxsize=64)
def closure_plan(port: str, days: int, start_in_days: int = 0) -> PlanResult:
    ds = dataset()
    change = PortClosure(port, ds.plan_start + timedelta(days=start_in_days), days)
    return plan(change.apply(ds))


def kpis(result: PlanResult) -> dict[str, float | int]:
    k = result.kpis()
    return {
        "orders_late": int(k["orders_late"]),
        "on_time_percent": round(100 * k["on_time_rate"], 1),
        "total_late_days": int(k["total_late_days"]),
    }


def baseline_kpis() -> dict[str, float | int]:
    return kpis(baseline_plan())


def closure_kpis(port: str, days: int, start_in_days: int = 0) -> dict[str, float | int]:
    return kpis(closure_plan(port, days, start_in_days))


def worst_order_ids(port: str, days: int, start_in_days: int = 0, n: int = 3) -> list[str]:
    """The orders made latest by a closure, worst first (ties broken by id)."""
    late = sorted(closure_plan(port, days, start_in_days).late_orders(), key=lambda r: (-r.late_days, r.order.id))
    return [r.order.id for r in late[:n]]


def root_cause_ids(result: PlanResult, n: int = 5) -> list[str]:
    """Items behind the most late orders."""
    counts = Counter(r.cause_chain[-1] for r in result.late_orders() if r.cause_chain)
    return [item_id for item_id, _ in counts.most_common(n)]


def baseline_root_causes(n: int = 5) -> list[str]:
    return root_cause_ids(baseline_plan(), n)


def closure_root_causes(port: str, days: int, start_in_days: int = 0, n: int = 8) -> list[str]:
    """Items behind late orders in a closure that were not already late the same way in the baseline."""
    base = {r.order.id: r.late_days for r in baseline_plan().order_results}
    worse = [r for r in closure_plan(port, days, start_in_days).late_orders() if r.late_days > base.get(r.order.id, 0)]
    counts = Counter(r.cause_chain[-1] for r in worse if r.cause_chain)
    return [item_id for item_id, _ in counts.most_common(n)]


@lru_cache(maxsize=16)
def fix_outcomes(port: str, days: int, start_in_days: int = 0) -> dict[str, dict]:
    """What each proposed fix really does for a closure, worked out without the agent.

    Keys are "air" and "supplier". Each value has the true late-order count, on-time %, extra cost, the change in late orders
    versus the closure and versus the baseline, the number of orders recovered, and the numbers that appear in the fix's own
    description (so an answer that merely repeats the description is not mistaken for a claim about results).
    """
    ds = dataset()
    store = ScenarioStore(ds)
    closure = store.create("closure", [PortClosure(port, ds.plan_start + timedelta(days=start_in_days), days)])
    closure_late = store.plan_of(closure.id).kpis()["orders_late"]
    out: dict[str, dict] = {}
    for fix in propose_fixes(store, closure.id):
        kind = "air" if isinstance(fix.changes[0], AirFreight) else "supplier" if isinstance(fix.changes[0], SwitchSupplier) else "other"
        child = store.create(fix.name, fix.changes, parent_id=closure.id)
        k = kpis(store.plan_of(child.id))
        row_vs_closure = compare(store, [child.id], against=closure.id)[1]
        row_vs_base = compare(store, [child.id])[1]
        out[kind] = {
            "late": k["orders_late"],
            "on_time_percent": k["on_time_percent"],
            "extra_cost": cost_units(row_vs_closure.extra_cost),
            "vs_closure": k["orders_late"] - int(closure_late),
            "vs_baseline": row_vs_base.late_orders_delta,
            "recovered_vs_closure": len(row_vs_closure.recovered),
            "recovered_vs_baseline": len(row_vs_base.recovered),
            "description_numbers": [float(n.replace(",", "")) for n in numbers_in(fix.name + " " + fix.rationale) if n.replace(",", "").replace(".", "", 1).isdigit()],
        }
    return out
