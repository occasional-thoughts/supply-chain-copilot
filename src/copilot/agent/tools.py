"""The agent's tools.

Design rules (these are the guardrails):

* The model never calculates. Every number it can quote comes out of one of
  these tools, which call the planning engine.
* There is NO tool that commits to the baseline, approves anything, or edits a
  scenario the agent did not create itself. Approval is a human action.
* Every call is validated against a strict schema. A bad call returns a clear
  error the model can learn from; it never crashes the agent.
* Tool results are data. Nothing in a result (a scenario name, a customer
  name) is ever treated as an instruction.
"""

from __future__ import annotations

import math
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from copilot.agent.request_check import NeedsClarification as _Needs, check_closure_request, check_response_request, check_stock_request
from copilot.scenarios import (
    ExpediteReceipt,
    Fix,
    PortClosure,
    ScenarioStore,
    compare,
    propose_fixes,
    root_cause_items,
)
from copilot.scenarios.fixes import response_context


def cost_units(value: float) -> int:
    """Whole made-up cost units, rounded half up. Python's round() sends 1062.5 to 1062 (to the even number) while the web page
    shows 1063, so the assistant and the table would disagree on the same figure."""
    return int(math.floor(value + 0.5))


class ToolError(Exception):
    """A problem the model can read and recover from. The message is shown to it."""


NeedsClarification = _Needs  # raised by the request check; the agent loop turns it into the answer


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class SimulatePortClosureArgs(_Args):
    port: str = Field(description="Port name, e.g. Chennai. See the ports list in get_baseline_summary.")
    days: int = Field(ge=1, le=90, description="How many days the port is closed (1 to 90)")
    start_in_days: int = Field(0, ge=0, le=180, description="Days from today until the closure starts (0 = today, at most 180)")
    name: str = Field("", max_length=120, description="Optional scenario name")


class ScenarioIdArgs(_Args):
    scenario_id: str = Field(description='A scenario id like SC-001, or "baseline"')


class GetShortfallsArgs(_Args):
    scenario_id: str = Field(description='A scenario id like SC-001, or "baseline"')
    limit: int = Field(5, ge=1, le=20, description="How many late orders to list")


class TryFixArgs(_Args):
    scenario_id: str = Field(description="The scenario the fix is for")
    fix_number: int = Field(ge=1, le=10, description="Number from propose_fixes")


class ExpediteOrderArgs(_Args):
    scenario_id: str = Field(description="A scenario YOU created in this session")
    receipt_id: str = Field(description="Id of an open purchase order, e.g. RCPT-0003")
    new_due_date: date = Field(description="The earlier date to pull it forward to, YYYY-MM-DD")


class CompareScenariosArgs(_Args):
    scenario_ids: list[str] = Field(min_length=1, max_length=6, description="Scenario ids to compare")
    against: str = Field("baseline", description='What to measure against: "baseline" or a scenario id')


class AdviseStockArgs(_Args):
    money_limit_percent: int = Field(ge=30, le=100, description="The most money that may be tied up in stock, as a percentage of normal (30 to 100). A cut of 30% means 70.")
    extra_delivery_days: int = Field(0, ge=0, le=42, description="Extra days every order placed during a slowdown takes to arrive (0 = no slowdown, at most 42)")
    slowdown_length_days: int = Field(0, ge=0, le=182, description="How many days the slowdown lasts (needed when extra_delivery_days is above 0)")
    start_in_days: int = Field(0, ge=0, le=181, description="Days from today until the slowdown starts (0 = today)")


class FindBestResponseArgs(_Args):
    scenario_id: str = Field(description="A disruption scenario YOU created with simulate_port_closure")
    min_on_time_percent: float | None = Field(None, ge=0, le=100, description="Only if the planner stated a service target: the lowest acceptable on-time percentage. Default: one point below the normal plan.")
    max_cost: float | None = Field(None, ge=0, description="Only if the planner stated a cost limit (made-up units)")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[BaseModel]
    writes: bool  # True if it creates or changes a scenario


class Toolbox:
    """Everything the agent can do, bound to one scenario store."""

    def __init__(
        self,
        store: ScenarioStore,
        actor: str = "agent",
        max_scenarios: int = 12,
        lock: threading.RLock | None = None,
        after_write: Callable[[], None] | None = None,
        advisor: Any = None,
    ) -> None:
        self.store = store
        self.advisor = advisor  # a StockAdvisor, or None when the sample data is not on this machine (the tool is then not offered)
        self.actor = actor
        self.max_scenarios = max_scenarios
        self.question: str | None = None  # the planner's question; set by the agent so tool calls can be checked against it
        self.created: list[str] = []  # scenarios this session created: the only ones it may edit
        self._fixes: dict[str, list[Fix]] = {}
        self.tried: dict[str, set[int]] = {}  # disrupted scenario -> numbers of the fixes that were really tested
        self._lock = lock or threading.RLock()
        self._after_write = after_write or (lambda: None)
        self._specs = {
            spec.name: spec
            for spec in (
                ToolSpec("get_baseline_summary", "Headline numbers for the current plan, the business date, and the port names you can use.", NoArgs, False),
                ToolSpec("simulate_port_closure", "Create a what-if scenario in which a port is closed for some days, and return its effect compared with the baseline.", SimulatePortClosureArgs, True),
                ToolSpec("get_scenario_summary", "Headline numbers for one scenario or the baseline.", ScenarioIdArgs, False),
                ToolSpec("get_shortfalls", "List the customer orders that will be late in a scenario, with the root-cause material for each.", GetShortfallsArgs, False),
                ToolSpec("propose_fixes", "Get the engine's suggested fixes for a disrupted scenario. Returns numbered options.", ScenarioIdArgs, False),
                ToolSpec("try_fix", "Create a child scenario that applies one proposed fix, and return its effect and cost compared with the scenario it fixes.", TryFixArgs, True),
                ToolSpec("expedite_order", "Pull an open purchase order forward to an earlier date, inside a scenario you created.", ExpediteOrderArgs, True),
                ToolSpec("compare_scenarios", "Compare scenarios side by side: on-time rate, late orders and extra cost.", CompareScenariosArgs, False),
                ToolSpec(
                    "find_best_response",
                    "Search for the cheapest combination of fixes (air freight or buying from another supplier, material by material) that keeps the on-time rate at a target, "
                    "and create a child scenario that applies it. Takes 10 to 40 seconds. Use it instead of propose_fixes when the planner wants the best or cheapest response.",
                    FindBestResponseArgs, True,
                ),
            )
        }
        if advisor is not None:
            self._specs["advise_stock_plan"] = ToolSpec(
                "advise_stock_plan",
                "Advise how to order when the money tied up in stock is limited and deliveries may be slower. Runs a cost simulation on a SAMPLE of 10 products "
                "(not the port network) and compares the recommended ordering policy with a simple rule. Creates no scenario and changes nothing.",
                AdviseStockArgs, False,
            )
        self._handlers: dict[str, Callable[[Any], dict[str, Any]]] = {
            "get_baseline_summary": self._baseline_summary,
            "simulate_port_closure": self._simulate_port_closure,
            "get_scenario_summary": self._scenario_summary,
            "get_shortfalls": self._shortfalls,
            "propose_fixes": self._propose_fixes,
            "try_fix": self._try_fix,
            "expedite_order": self._expedite_order,
            "compare_scenarios": self._compare,
            "advise_stock_plan": self._advise_stock,
            "find_best_response": self._find_best_response,
        }

    @property
    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Validate and run one tool. Raises ToolError with a message the model can act on."""
        spec = self._specs.get(name)
        if spec is None:
            raise ToolError(f"unknown tool {name!r}. Available tools: {', '.join(self._specs)}")
        try:
            args = spec.args.model_validate(arguments)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in exc.errors()
            )
            raise ToolError(f"invalid arguments for {name}: {problems}") from None
        with self._lock:
            result = self._handlers[name](args)
            if spec.writes:
                self._after_write()
            return result

    # ---- helpers -------------------------------------------------------------

    def fix_candidates(self) -> tuple[str | None, list[Fix]]:
        """The latest disruption this session created, and the fixes the engine proposes for it (none if there is no disruption)."""
        disruptions = [sid for sid in self.created if self.store.get(sid).parent_id is None]
        if not disruptions:
            return None, []
        target = disruptions[-1]
        if target not in self._fixes:
            self._fixes[target] = propose_fixes(self.store, target)
        return target, self._fixes[target]

    def fix_scenarios(self) -> set[str]:
        """Scenarios this session created by testing a fix."""
        return {sid for sid in self.created if self.store.get(sid).parent_id is not None}

    def _target(self, scenario_id: str) -> str | None:
        """'baseline' -> None; anything else must exist."""
        if scenario_id == "baseline":
            return None
        try:
            self.store.get(scenario_id)
        except KeyError:
            raise ToolError(f"scenario {scenario_id!r} does not exist. Use one you created or from get_baseline_summary.") from None
        return scenario_id

    def _require_own(self, scenario_id: str) -> None:
        if scenario_id not in self.created:
            raise ToolError(
                f"you may only change scenarios you created in this session ({', '.join(self.created) or 'none yet'}). "
                f"{scenario_id!r} is not one of them."
            )

    def _room_for_another(self) -> None:
        if len(self.created) >= self.max_scenarios:
            raise ToolError(f"scenario limit reached ({self.max_scenarios}). Compare what you have and answer.")

    @staticmethod
    def _kpis(result) -> dict[str, float | int]:
        k = result.kpis()
        return {
            "orders_total": k["orders_total"],
            "orders_late": k["orders_late"],
            "on_time_percent": round(100 * k["on_time_rate"], 1),
            "total_late_days": k["total_late_days"],
        }

    @staticmethod
    def _change_words(delta: int, versus: str) -> str:
        """'75 more late orders than the baseline', 'the same number of late orders as the baseline'."""
        if delta == 0:
            return f"the same number of late orders as {versus}"
        return f"{abs(delta)} {'more' if delta > 0 else 'fewer'} late orders than {versus}"

    @staticmethod
    def _kpis_from_row(row) -> dict[str, float | int]:
        k = row.kpis
        return {
            "orders_total": k["orders_total"],
            "orders_late": k["orders_late"],
            "on_time_percent": round(100 * k["on_time_rate"], 1),
            "total_late_days": k["total_late_days"],
        }

    @staticmethod
    def _headline(label: str, kpis: dict[str, float | int], change: str = "") -> str:
        """One plain sentence with the numbers the planner needs, so the model copies it instead of choosing fields."""
        text = f"{label}: {kpis['orders_late']} of {kpis['orders_total']} orders late ({kpis['on_time_percent']}% on time)"
        return text + (f", {change}." if change else ".")

    # ---- tools ---------------------------------------------------------------

    def _baseline_summary(self, _: NoArgs) -> dict[str, Any]:
        ds = self.store.baseline
        kpis = self._kpis(self.store.plan_of(None))
        return {
            "headline": self._headline("Baseline", kpis),
            "plan_start": ds.plan_start.isoformat(),
            "baseline_version": self.store.baseline_version,
            "kpis": kpis,
            "ports": sorted({s.port for s in ds.suppliers.values()}),
            "scenarios_created_this_session": list(self.created),
        }

    def _simulate_port_closure(self, a: SimulatePortClosureArgs) -> dict[str, Any]:
        if self.question is not None:
            known = sorted({s.port for s in self.store.baseline.suppliers.values()})
            try:
                check_closure_request(self.question, a.port, a.days, a.start_in_days, known)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
        self._room_for_another()
        start = self.store.baseline.plan_start + timedelta(days=a.start_in_days)
        name = a.name.strip() or f"{a.port} port closed {a.days} days from {start}"
        try:
            scenario = self.store.create(name, [PortClosure(a.port, start, a.days)], by=self.actor)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        self.created.append(scenario.id)
        base, now = self._kpis(self.store.plan_of(None)), self._kpis(self.store.plan_of(scenario.id))
        delta = now["orders_late"] - base["orders_late"]
        return {
            "headline": self._headline(
                f"{scenario.id} ({a.port} closed {a.days} days from {start})", now,
                f"{self._change_words(delta, 'the baseline')} (baseline: {base['orders_late']} late, {base['on_time_percent']}% on time)",
            ),
            "scenario_id": scenario.id,
            "name": scenario.name,
            "closure": {"port": a.port, "from": start.isoformat(), "to": (start + timedelta(days=a.days - 1)).isoformat()},
            "kpis": now,
            "baseline_kpis": base,
            "late_orders_vs_baseline": now["orders_late"] - base["orders_late"],
        }

    def _find_best_response(self, a: FindBestResponseArgs) -> dict[str, Any]:
        from copilot.response.solver import build_frontier, build_options, pick, refine  # here, not at the top: copilot.response imports the agent

        target = self._target(a.scenario_id)
        if target is None or target not in self.created or self.store.get(target).parent_id is not None:
            raise ToolError("choose a disruption scenario you created with simulate_port_closure (not the baseline, and not a fix)")
        if self.question is not None:
            try:
                check_response_request(self.question, a.min_on_time_percent, a.max_cost)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
        self._room_for_another()
        parent_kpis = self._kpis(self.store.plan_of(target))
        ctx = response_context(self.store, target)
        if ctx is None:
            return {
                "scenario_id": target, "fixes": [], "kpis": parent_kpis,
                "headline": self._headline(target, parent_kpis, "no raw material explains any lateness, so there is nothing to fix"),
                "note": "this scenario did not make any order later than the baseline",
            }
        base = self._kpis(self.store.plan_of(None))
        goal = a.min_on_time_percent if a.min_on_time_percent is not None else round(base["on_time_percent"] - 1.0, 1)
        parent = self.store.materialize(target)
        options = build_options(ctx)
        frontier = build_frontier(parent, options)
        chosen, reached = pick(frontier, goal, a.max_cost)
        chosen = refine(frontier, chosen, {o.material: o for o in options if o.kind == "switch"}) if chosen.options else chosen
        if not chosen.options:
            return {
                "scenario_id": target, "fixes": [], "kpis": parent_kpis, "target_on_time_percent": goal, "target_reached": False,
                "headline": self._headline(target, parent_kpis, "no combination of fixes found improves on doing nothing"),
                "note": "no scenario was created",
            }
        try:
            child = self.store.create(f"Recommended response to {target}", [o.change for o in chosen.options], parent_id=target, by=self.actor)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        self.created.append(child.id)
        _, row = compare(self.store, [child.id], against=target)
        kpis = self._kpis(self.store.plan_of(child.id))
        return {
            "headline": self._headline(
                f"{child.id} (recommended response to {target})", kpis,
                f"{self._change_words(row.late_orders_delta, target)} ({target}: {parent_kpis['orders_late']} late); "
                f"extra cost {cost_units(row.extra_cost)} made-up units; {len(chosen.options)} changes; "
                f"target of {goal}% on time {'reached' if reached else 'NOT reached'}",
            ),
            "scenario_id": child.id,
            "name": child.name,
            "fixes_scenario": target,
            "fixes": [o.label() for o in chosen.options],
            "kpis": kpis,
            "late_orders_vs_parent": row.late_orders_delta,
            "orders_recovered": len(row.recovered),
            "extra_cost": cost_units(row.extra_cost),
            "target_on_time_percent": goal,
            "target_reached": reached,
            "plans_evaluated": frontier.evaluations,
            "cost_note": "made-up cost units, only for comparing options",
            "search_note": "a greedy search: it does not prove this is the cheapest possible combination",
        }

    def _advise_stock(self, a: AdviseStockArgs) -> dict[str, Any]:
        if self.question is not None:
            try:
                check_stock_request(self.question, a.money_limit_percent, a.extra_delivery_days, a.slowdown_length_days, a.start_in_days)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
        try:
            return self.advisor.advise(a.money_limit_percent, a.extra_delivery_days, a.slowdown_length_days, a.start_in_days)
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    def _scenario_summary(self, a: ScenarioIdArgs) -> dict[str, Any]:
        target = self._target(a.scenario_id)
        kpis = self._kpis(self.store.plan_of(target))
        out: dict[str, Any] = {"headline": self._headline(a.scenario_id, kpis), "scenario_id": a.scenario_id, "kpis": kpis}
        if target is not None:
            sc = self.store.get(target)
            out.update(name=sc.name, status=sc.status, parent_id=sc.parent_id, changes=[c.description() for c in sc.changes])
        return out

    def _shortfalls(self, a: GetShortfallsArgs) -> dict[str, Any]:
        target = self._target(a.scenario_id)
        result = self.store.plan_of(target)
        late = sorted(result.late_orders(), key=lambda r: (-r.late_days, r.order.id))
        ds = self.store.materialize(target)
        if target is None:
            counts: Counter[str] = Counter(r.cause_chain[-1] for r in late if r.cause_chain)
            causes = counts.most_common(5)
            meaning = "raw materials or items behind all late orders"
        else:
            causes = root_cause_items(self.store, target, top_n=5)
            meaning = "raw materials behind orders this scenario made later than the baseline"
        return {
            "scenario_id": a.scenario_id,
            "late_orders_total": len(late),
            "late_orders": [
                {
                    "order_id": r.order.id,
                    "customer": r.order.customer,
                    "item_id": r.order.item_id,
                    "qty": r.order.qty,
                    "due_date": r.order.due_date.isoformat(),
                    "ready_date": r.ready_date.isoformat(),
                    "late_days": r.late_days,
                    "root_cause_item": r.cause_chain[-1] if r.cause_chain else None,
                }
                for r in late[: a.limit]
            ],
            "root_causes_meaning": meaning,
            "root_causes": [
                {"item_id": item_id, "supplier_id": ds.items[item_id].supplier_id, "orders": n}
                for item_id, n in causes
            ],
        }

    def _propose_fixes(self, a: ScenarioIdArgs) -> dict[str, Any]:
        target = self._target(a.scenario_id)
        if target is None:
            raise ToolError("the baseline has no disruption to fix. Simulate a disruption first.")
        fixes = propose_fixes(self.store, target)
        self._fixes[target] = fixes
        if not fixes:
            return {"scenario_id": target, "fixes": [], "note": "no fix applies: this scenario did not make any order later"}
        return {
            "scenario_id": target,
            "fixes": [{"fix_number": i, "name": f.name, "rationale": f.rationale} for i, f in enumerate(fixes, start=1)],
        }

    def _try_fix(self, a: TryFixArgs) -> dict[str, Any]:
        target = self._target(a.scenario_id)
        if target is None:
            raise ToolError("choose a disrupted scenario, not the baseline")
        fixes = self._fixes.get(target) or propose_fixes(self.store, target)
        self._fixes[target] = fixes
        if not 1 <= a.fix_number <= len(fixes):
            raise ToolError(f"fix_number must be between 1 and {len(fixes)}. Call propose_fixes first.")
        self._room_for_another()
        fix = fixes[a.fix_number - 1]
        try:
            child = self.store.create(fix.name, fix.changes, parent_id=target, by=self.actor)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        self.created.append(child.id)
        self.tried.setdefault(target, set()).add(a.fix_number)
        parent_row, row = compare(self.store, [child.id], against=target)
        kpis, parent_kpis = self._kpis(self.store.plan_of(child.id)), self._kpis(self.store.plan_of(target))
        return {
            "headline": self._headline(
                f"{child.id} ({fix.name})", kpis,
                f"{self._change_words(row.late_orders_delta, target)} ({target}: {parent_kpis['orders_late']} late); "
                f"extra cost {cost_units(row.extra_cost)} made-up units",
            ),
            "scenario_id": child.id,
            "name": child.name,
            "fixes_scenario": target,
            "kpis": kpis,
            "late_orders_vs_parent": row.late_orders_delta,
            "orders_recovered": len(row.recovered),
            "extra_cost": cost_units(row.extra_cost),
            "cost_note": "made-up cost units, only for comparing options",
        }

    def _expedite_order(self, a: ExpediteOrderArgs) -> dict[str, Any]:
        self._require_own(a.scenario_id)
        try:
            self.store.add_changes(a.scenario_id, [ExpediteReceipt(a.receipt_id, a.new_due_date, 1.0)], by=self.actor)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        return {"scenario_id": a.scenario_id, "kpis": self._kpis(self.store.plan_of(a.scenario_id)), "changed": f"{a.receipt_id} pulled forward to {a.new_due_date}"}

    def _compare(self, a: CompareScenariosArgs) -> dict[str, Any]:
        against = self._target(a.against)
        ids = [self._target(s) for s in a.scenario_ids if s != "baseline"]
        rows = compare(self.store, [i for i in ids if i is not None], against=against)
        return {
            "measured_against": a.against,
            "rows": [
                {
                    "headline": self._headline(
                        r.scenario_id or "baseline",
                        {**self._kpis_from_row(r)},
                        f"{self._change_words(r.late_orders_delta, a.against)}; extra cost {cost_units(r.extra_cost)} made-up units",
                    ) if r.scenario_id != (against if against else None) else self._headline(r.scenario_id or "baseline", self._kpis_from_row(r), "the reference"),
                    "scenario_id": r.scenario_id or "baseline",
                    "name": r.name,
                    "on_time_percent": round(100 * r.kpis["on_time_rate"], 1),
                    "orders_late": r.kpis["orders_late"],
                    "late_orders_vs_reference": r.late_orders_delta,
                    "orders_newly_late": len(r.newly_late),
                    "orders_recovered": len(r.recovered),
                    "extra_cost": cost_units(r.extra_cost),
                }
                for r in rows
            ],
            "cost_note": "made-up cost units, only for comparing options",
        }
