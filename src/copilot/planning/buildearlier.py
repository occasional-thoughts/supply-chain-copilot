"""Propose building earlier, with a linear program, and check the proposal by re-planning.

Why: when a work centre is overloaded in the days just before orders are due, some orders finish late. Building some of the
work in earlier, quieter days fixes that, at the price of holding stock longer.

The program (solved with PuLP and the HiGHS solver):
* x[o, d] = hours of order o built on day d, for each day d the work centre is open between today
  and the order's ready-by day (components are not treated as a limit: see below).
* Every order's hours must be built (a penalised shortfall variable keeps the program solvable when they cannot all fit).
* Per day, the hours built on a work centre cannot exceed its capacity.
* Minimise the hours-days of earliness (hours x days before the ready-by day) plus a large penalty on shortfall.

Components: the program may start an order as early as today even when its components arrive later in the current plan. The
override moves the order's release date earlier, and the engine's bill-of-materials explosion then asks for its components
earlier. That is solved and re-planned in up to a few rounds; whether it worked is read from the final re-plan.

The program picks which day each order's work starts. That is turned into a lead-time override for that item and need date and
the dataset is planned again by the real engine. The result reported is what the engine says, never the program's own claim.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

import pulp

from copilot.models import Dataset, ItemOverride
from copilot.planning.capacity import EPSILON, CapacityBook, overloaded_days, rough_cut_load
from copilot.planning.engine import PlanResult, PlannedOrder, plan
from copilot.workdays import WorkCalendar

SHORTFALL_PENALTY = 10_000.0
USED = 1e-6


@dataclass(frozen=True)
class OrderShift:
    po_id: str
    item_id: str
    resource_id: str
    need_date: date
    current_start: date
    proposed_start: date
    hours: float


@dataclass
class BuildEarlierProposal:
    shifts: list[OrderShift]                 # only orders whose start moves earlier
    overrides: list[ItemOverride]
    unscheduled_hours: float                 # hours the program could not fit at all
    objective: float
    orders_considered: int
    note: str = ""
    unplaced: dict[str, float] = field(default_factory=dict)  # order id -> hours that fit nowhere before its deadline


@dataclass
class ProposalCheck:
    """Before and after, both measured by the planning engine."""

    before: dict[str, float]
    after: dict[str, float]

    @property
    def late_orders_removed(self) -> int:
        return int(self.before["orders_late"] - self.after["orders_late"])

    @property
    def improved(self) -> bool:
        return (self.after["orders_late"], self.after["total_late_days"]) < (
            self.before["orders_late"], self.before["total_late_days"]
        )


def propose_build_earlier(ds: Dataset, today: date | None = None, max_rounds: int = 4) -> BuildEarlierProposal:
    """Solve, apply the lead-time overrides, plan again, and repeat while capacity still delays orders (at most `max_rounds`).

    The program may start an order as early as today, even if its components arrive later in the current plan. The override
    that results moves the order's release date earlier, and the engine's bill-of-materials explosion then asks for the
    components earlier too. Whether that works is decided by the re-plan of the next round, not by the program.
    """
    today = today or ds.plan_start
    shifts: list[OrderShift] = []
    lead_for: dict[tuple[str, date], int] = {}
    unplaced: dict[str, float] = {}
    considered = 0
    objective = 0.0
    note = ""
    current = ds
    for round_number in range(1, max_rounds + 1):
        result = plan(current, today)
        orders = [po for po in result.planned_orders if po.resource_id is not None and po.hours > EPSILON]
        if round_number == 1:
            considered = len(orders)
            if not orders:
                return BuildEarlierProposal([], [], 0.0, 0.0, 0, "no order uses a work centre")
        if all(po.capacity_delay_days == 0 for po in orders):
            note = "no order is delayed by capacity, nothing to move" if round_number == 1 else f"capacity delays gone after round {round_number - 1}"
            break
        round_shifts, unplaced, objective = _solve_round(current, orders, today)
        new_overrides = _overrides(current, round_shifts, current_calendar(current), lead_for)
        if not new_overrides:
            note = f"round {round_number}: the program found nothing it could move earlier"
            break
        shifts.extend(round_shifts)
        current = replace(current, item_overrides=[*current.item_overrides, *new_overrides])
        note = f"{round_number} round(s) of solve and re-plan"
    overrides = [ItemOverride(item, need, need, lead_time_days=lead, label="build earlier (capacity)")
                 for (item, need), lead in sorted(lead_for.items(), key=lambda kv: (kv[0][1], kv[0][0]))]
    return BuildEarlierProposal(shifts, overrides, sum(unplaced.values()), objective, considered, note, unplaced)


def current_calendar(ds: Dataset) -> WorkCalendar:
    return ds.calendar or WorkCalendar(weekend=frozenset())


def _solve_round(ds: Dataset, orders: list[PlannedOrder], today: date) -> tuple[list[OrderShift], dict[str, float], float]:
    book = CapacityBook(ds)
    calendar = book.calendar
    windows: dict[str, list[date]] = {}
    deadlines: dict[str, date] = {}
    first_day = calendar.start_on(today)
    for po in orders:
        deadline = _ready_by(po, calendar)
        deadlines[po.id] = deadline
        windows[po.id] = [d for d in _days(first_day, deadline) if book.capacity_on(po.resource_id, d) > EPSILON]

    problem = pulp.LpProblem("build_earlier", pulp.LpMinimize)
    x = {
        (po.id, d): pulp.LpVariable(f"x_{i}_{k}", lowBound=0)
        for i, po in enumerate(orders)
        for k, d in enumerate(windows[po.id])
    }
    short = {po.id: pulp.LpVariable(f"short_{i}", lowBound=0) for i, po in enumerate(orders)}
    problem += pulp.lpSum(
        var * (deadlines[po_id] - d).days for (po_id, d), var in x.items()
    ) + SHORTFALL_PENALTY * pulp.lpSum(short.values())
    for po in orders:
        problem += pulp.lpSum(x[(po.id, d)] for d in windows[po.id]) + short[po.id] == po.hours
    by_day: dict[tuple[str, date], list] = {}
    for po in orders:
        for d in windows[po.id]:
            by_day.setdefault((po.resource_id, d), []).append(x[(po.id, d)])
    for (resource_id, d), variables in by_day.items():
        problem += pulp.lpSum(variables) <= book.capacity_on(resource_id, d)

    status = problem.solve(_solver())
    if pulp.LpStatus[status] != "Optimal":
        raise RuntimeError(f"the build-earlier program did not solve: {pulp.LpStatus[status]}")

    shifts: list[OrderShift] = []
    for po in orders:
        used_days = [d for d in windows[po.id] if (x[(po.id, d)].value() or 0.0) > USED]
        if not used_days:
            continue
        proposed = min(used_days)
        current = po.start_date or po.release_date
        if proposed < current:
            shifts.append(OrderShift(po.id, po.item_id, po.resource_id, po.need_date, current, proposed, po.hours))
    unplaced = {po.id: short[po.id].value() for po in orders if (short[po.id].value() or 0.0) > USED}
    return shifts, unplaced, pulp.value(problem.objective) or 0.0


def apply_proposal(ds: Dataset, proposal: BuildEarlierProposal) -> Dataset:
    return replace(ds, item_overrides=[*ds.item_overrides, *proposal.overrides])


def check_proposal(ds: Dataset, proposal: BuildEarlierProposal, today: date | None = None) -> ProposalCheck:
    """Plan the dataset with and without the proposal, using the real engine, and compare."""
    before = _measure(ds, today)
    after = _measure(apply_proposal(ds, proposal), today)
    return ProposalCheck(before, after)


# ---- helpers -------------------------------------------------------------------------------------------------------


def _measure(ds: Dataset, today: date | None) -> dict[str, float]:
    result = plan(ds, today)
    kpis = result.kpis()
    loads = rough_cut_load(ds, result.planned_orders, today)
    return {
        "orders_late": kpis["orders_late"],
        "total_late_days": kpis["total_late_days"],
        "capacity_delay_days": sum(po.capacity_delay_days for po in result.planned_orders),
        "overloaded_resource_days": len(overloaded_days(loads)),
        "overload_hours": round(sum(e.overload_hours for e in overloaded_days(loads)), 6),
    }


def _solver():
    try:
        solver = pulp.HiGHS(msg=False)
        if solver.available():
            return solver
    except Exception:  # noqa: BLE001 - fall back when highspy is missing
        pass
    return pulp.PULP_CBC_CMD(msg=False)


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range(max(0, (end - start).days + 1))]


def _ready_by(po: PlannedOrder, calendar: WorkCalendar) -> date:
    return calendar.ready_by(po.need_date)


def _input_ready(layer, today: date) -> date:
    from copilot.planning.engine import _layer_date  # the engine's own answer: when this supply really arrives

    return _layer_date(layer, today)


def _overrides(
    ds: Dataset, shifts: list[OrderShift], calendar: WorkCalendar, lead_for: dict[tuple[str, date], int]
) -> list[ItemOverride]:
    """Lead-time overrides for these shifts: one per (item, need date), the longest lead time any shifted order needs.

    `lead_for` keeps the longest lead time asked for so far across rounds. Returns the overrides that are new or longer.
    """
    wanted: dict[tuple[str, date], int] = {}
    for shift in shifts:
        item = ds.items[shift.item_id]
        if item.lead_time_unit == "working" and ds.calendar is not None:
            lead = ds.calendar.working_days_between(shift.proposed_start, ds.calendar.ready_by(shift.need_date))
        else:
            lead = (shift.need_date - shift.proposed_start).days
        key = (shift.item_id, shift.need_date)
        wanted[key] = max(wanted.get(key, 0), lead)
    fresh = []
    for key, lead in wanted.items():
        if lead > lead_for.get(key, -1):
            lead_for[key] = lead
            fresh.append(ItemOverride(key[0], key[1], key[1], lead_time_days=lead, label="build earlier (capacity)"))
    return sorted(fresh, key=lambda o: (o.start, o.item_id))
