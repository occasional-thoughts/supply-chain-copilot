"""Propose fixes for a disrupted scenario.

The proposals come from simple rules that look at the plan, not from an AI model.
Later the agent will choose among these, so that every number comes from the
engine and the model never invents one.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from copilot.models import ItemKind
from copilot.scenarios.changes import AirFreight, Change, SwitchSupplier
from copilot.scenarios.store import ScenarioStore

# Made-up cost units per unit shipped, to compare options. Not real prices.
AIR_FREIGHT_LEAD_TIME_DAYS = 5
AIR_FREIGHT_PREMIUM = 4.0
ALTERNATE_SUPPLIER_PREMIUM = 2.5
ALTERNATE_SUPPLIER_EXTRA_DAYS = 2


@dataclass
class Fix:
    name: str
    rationale: str
    changes: list[Change]


def root_cause_items(store: ScenarioStore, scenario_id: str | None, top_n: int = 10) -> list[tuple[str, int]]:
    """Raw materials behind the orders this scenario made WORSE than the baseline.

    Orders that were already late in the baseline for their own reasons are not
    counted unless the scenario made them later, because a fix for a disruption
    should target what the disruption caused.
    """
    ds = store.materialize(scenario_id)
    baseline_late = {r.order.id: r.late_days for r in store.plan_of(None).order_results}
    counts: Counter[str] = Counter()
    for result in store.plan_of(scenario_id).late_orders():
        if result.late_days <= baseline_late.get(result.order.id, 0):
            continue
        if result.cause_chain:
            counts[result.cause_chain[-1]] += 1
    raw = [(item_id, n) for item_id, n in counts.most_common() if ds.items[item_id].kind is ItemKind.RAW]
    return raw[:top_n]


def propose_fixes(store: ScenarioStore, scenario_id: str, top_n: int = 10) -> list[Fix]:
    ds = store.materialize(scenario_id)
    bottlenecks = root_cause_items(store, scenario_id, top_n)
    if not bottlenecks:
        return []
    item_ids = [item_id for item_id, _ in bottlenecks]
    delayed = sum(n for _, n in bottlenecks)

    # The fix only needs to apply while the blockage that hurts these items is in force.
    suppliers_in_play = {ds.items[i].supplier_id for i in item_ids}
    relevant = [b for b in ds.blockages if b.supplier_ids & suppliers_in_play]
    if not relevant:
        return []  # the lateness is not caused by a blockage, so these fixes do not apply
    window_start = min(b.start for b in relevant)
    window_end = max(b.end for b in relevant)

    fixes = [
        Fix(
            name=f"Air-freight the {len(item_ids)} main bottleneck materials",
            rationale=(
                f"These {len(item_ids)} raw materials are the root cause of {delayed} orders made later by the disruption. "
                f"For orders needed {window_start} to {window_end}, air freight skips the port and "
                f"takes {AIR_FREIGHT_LEAD_TIME_DAYS} days, at {AIR_FREIGHT_PREMIUM} cost units extra per unit."
            ),
            changes=[
                AirFreight(
                    tuple(item_ids), AIR_FREIGHT_LEAD_TIME_DAYS, AIR_FREIGHT_PREMIUM, window_start, window_end
                )
            ],
        )
    ]

    # Suppliers that are not blocked, fastest first.
    blocked = {sid for b in ds.blockages for sid in b.supplier_ids}
    open_suppliers = sorted(
        (s for s in ds.suppliers.values() if s.id not in blocked), key=lambda s: s.lead_time_days
    )
    switches: list[Change] = []
    for item_id in item_ids:
        item = ds.items[item_id]
        if item.supplier_id in blocked and open_suppliers:
            alternate = open_suppliers[0]
            switches.append(
                SwitchSupplier(
                    item_id,
                    alternate.id,
                    alternate.lead_time_days + ALTERNATE_SUPPLIER_EXTRA_DAYS,
                    ALTERNATE_SUPPLIER_PREMIUM,
                    window_start,
                    window_end,
                )
            )
    if switches:
        fixes.append(
            Fix(
                name=f"Buy {len(switches)} bottleneck materials from an unaffected supplier",
                rationale=(
                    f"Moves them to {open_suppliers[0].id} ({open_suppliers[0].lead_time_days}-day lead time "
                    f"plus {ALTERNATE_SUPPLIER_EXTRA_DAYS} days to set up), at "
                    f"{ALTERNATE_SUPPLIER_PREMIUM} cost units extra per unit."
                ),
                changes=switches,
            )
        )
    return fixes


@dataclass(frozen=True)
class ResponseContext:
    """What a response to a disruption can use: the bottleneck materials, the window the fixes apply to, and the fastest unaffected supplier."""

    bottlenecks: list[tuple[str, int]]   # (raw material, orders it made later), most orders first
    window_start: object                 # date
    window_end: object                   # date
    alternate_id: str | None             # the fastest supplier that is not blocked, if any
    alternate_lead_time_days: int | None
    blocked_items: frozenset[str]        # bottleneck materials whose own supplier is blocked (the only ones a supplier switch can help)


def response_context(store: ScenarioStore, scenario_id: str, top_n: int = 14) -> ResponseContext | None:
    """The same reading of a disruption that `propose_fixes` uses, for a finer search. None if no blockage explains the lateness."""
    ds = store.materialize(scenario_id)
    bottlenecks = root_cause_items(store, scenario_id, top_n)
    if not bottlenecks:
        return None
    suppliers_in_play = {ds.items[i].supplier_id for i, _ in bottlenecks}
    relevant = [b for b in ds.blockages if b.supplier_ids & suppliers_in_play]
    if not relevant:
        return None
    blocked = {sid for b in ds.blockages for sid in b.supplier_ids}
    open_suppliers = sorted((s for s in ds.suppliers.values() if s.id not in blocked), key=lambda s: s.lead_time_days)
    alternate = open_suppliers[0] if open_suppliers else None
    return ResponseContext(
        bottlenecks, min(b.start for b in relevant), max(b.end for b in relevant),
        alternate.id if alternate else None, alternate.lead_time_days if alternate else None,
        frozenset(i for i, _ in bottlenecks if ds.items[i].supplier_id in blocked),
    )
