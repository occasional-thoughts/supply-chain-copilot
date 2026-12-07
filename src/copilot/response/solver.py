"""Searching for a response to a disruption: which raw materials to air-freight or buy elsewhere, to get the order book back on time
at the lowest extra cost.

The engine's two ready-made fixes treat the ten worst materials as one block. This looks at each material on its own: for every
bottleneck material it may air-freight it or buy it from the fastest unaffected supplier (one or the other, or nothing), tries each
alone, then builds a combination, adding options in order of gain per cost while they help. Every number comes from re-planning with
the real engine; nothing is estimated.

It is a greedy search, not a proof of the cheapest answer. Fixes interact (an order may need two late materials fixed before it is
rescued), so a material whose fix helps nothing alone is never tried, and the order of adding matters. `scripts/response_eval.py`
measures how far this is from the best combination on small cases.

These functions never touch the scenario store: they take the data of a scenario as it is now and return results, so they can run
while other requests are served.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Sequence

from copilot.models import Dataset
from copilot.planning import plan
from copilot.scenarios.changes import AirFreight, Change, SwitchSupplier
from copilot.scenarios.fixes import (
    AIR_FREIGHT_LEAD_TIME_DAYS,
    AIR_FREIGHT_PREMIUM,
    ALTERNATE_SUPPLIER_EXTRA_DAYS,
    ALTERNATE_SUPPLIER_PREMIUM,
    ResponseContext,
)


@dataclass(frozen=True)
class Option:
    material: str
    kind: str          # "air" or "switch"
    change: Change
    supplier: str = ""  # for a switch

    @property
    def key(self) -> tuple[str, str]:
        return (self.material, self.kind)

    def label(self) -> str:
        if self.kind == "air":
            return f"air-freight {self.material} ({AIR_FREIGHT_LEAD_TIME_DAYS}-day lead time)"
        return f"buy {self.material} from {self.supplier}"


@dataclass(frozen=True)
class Outcome:
    late_orders: int
    late_days: int
    extra_cost: float
    on_time_percent: float


@dataclass(frozen=True)
class Point:
    """One response: a set of options and what the plan looks like with them applied."""

    options: tuple[Option, ...]
    outcome: Outcome


@dataclass
class Frontier:
    start: Outcome                    # the disrupted plan with no response
    points: list[Point]               # cheapest first; each has strictly fewer late orders than every cheaper one; first is "do nothing"
    candidates: int
    evaluations: int
    seconds: float
    _evaluate: Callable[[Sequence[Option]], Outcome] = field(repr=False, default=None)  # type: ignore[assignment]


def build_options(ctx: ResponseContext) -> list[Option]:
    options: list[Option] = []
    for material, _ in ctx.bottlenecks:
        options.append(Option(material, "air", AirFreight((material,), AIR_FREIGHT_LEAD_TIME_DAYS, AIR_FREIGHT_PREMIUM, ctx.window_start, ctx.window_end)))
        if material in ctx.blocked_items and ctx.alternate_id is not None:
            options.append(Option(
                material, "switch",
                SwitchSupplier(material, ctx.alternate_id, ctx.alternate_lead_time_days + ALTERNATE_SUPPLIER_EXTRA_DAYS,
                               ALTERNATE_SUPPLIER_PREMIUM, ctx.window_start, ctx.window_end),
                supplier=ctx.alternate_id,
            ))
    return options


def evaluator(parent: Dataset) -> Callable[[Sequence[Change]], Outcome]:
    """Plan `parent` with the given changes added; cost is the sum of each change's cost on the final plan, as `compare` does it."""

    def run(changes: Sequence[Change]) -> Outcome:
        ds = parent
        for change in changes:
            ds = change.apply(ds)
        result = plan(ds)
        cost, base = 0.0, parent
        for change in changes:
            cost += change.cost(base, result)
            base = change.apply(base)
        k = result.kpis()
        return Outcome(int(k["orders_late"]), int(k["total_late_days"]), float(cost), round(100 * float(k["on_time_rate"]), 1))

    return run


def build_frontier(parent: Dataset, options: list[Option], max_evaluations: int = 80) -> Frontier:
    started = time.perf_counter()
    run = evaluator(parent)
    cache: dict[frozenset, Outcome] = {}
    count = [0]

    def evaluate(chosen: Sequence[Option]) -> Outcome:
        key = frozenset(o.key for o in chosen)
        if key not in cache:
            count[0] += 1
            cache[key] = run([o.change for o in chosen])
        return cache[key]

    def affordable(chosen: Sequence[Option]) -> bool:
        return frozenset(o.key for o in chosen) in cache or count[0] < max_evaluations

    start = evaluate([])
    alone = []
    for option in options:
        if count[0] >= max(2, max_evaluations * 2 // 3):  # keep a third of the budget for building the combination
            break
        r = evaluate([option])
        gain = start.late_days - r.late_days
        if gain > 0:
            alone.append((gain / max(r.extra_cost, 1.0), option))
    alone.sort(key=lambda x: -x[0])

    def walk(candidates: list[tuple[float, Option]]) -> list[Point]:
        """Add options one at a time, best gain per cost first, keeping only those that cut late days."""
        chosen: list[Option] = []
        current = start
        steps = [Point((), start)]
        for _, option in candidates:
            if any(o.material == option.material for o in chosen) or not affordable([*chosen, option]):
                continue
            r = evaluate([*chosen, option])
            if r.late_days < current.late_days:
                chosen.append(option)
                current = r
                steps.append(Point(tuple(chosen), r))
        return steps

    path = walk(alone)
    # One option per material, and the cheaper kind usually ranks first, so the walk above may never use air freight, which saves
    # more orders at a higher price. A second walk with air freight only covers that end of the range.
    if any(o.kind == "switch" for pt in path for o in pt.options) and any(o.kind == "air" for _, o in alone):
        path += walk([(g, o) for g, o in alone if o.kind == "air"])

    points: list[Point] = []
    for p in sorted(path, key=lambda p: p.outcome.extra_cost):
        if not points or p.outcome.late_orders < points[-1].outcome.late_orders:
            points.append(p)
    return Frontier(start, points, len(options), count[0], time.perf_counter() - started, evaluate)


def refine(frontier: Frontier, point: Point, alternatives: dict[str, Option] | None = None) -> Point:
    """Cheapen a chosen response without losing service: drop an option if the late orders do not rise, then swap an air-freight
    for the supplier switch of the same material where one exists and it does not hurt."""
    evaluate = frontier._evaluate
    target = point.outcome.late_orders
    options = list(point.options)
    for option in sorted(options, key=lambda o: -evaluate([o]).extra_cost):
        trial = [o for o in options if o is not option]
        if evaluate(trial).late_orders <= target:
            options = trial
    for i, option in enumerate(list(options)):
        swap = (alternatives or {}).get(option.material)
        if option.kind == "air" and swap is not None:
            trial = [*options[:i], swap, *options[i + 1:]]
            if evaluate(trial).late_orders <= target and evaluate(trial).extra_cost < evaluate(options).extra_cost:
                options = trial
    return Point(tuple(options), evaluate(options))


def pick(frontier: Frontier, target_on_time_percent: float, max_cost: float | None = None) -> tuple[Point, bool]:
    """The cheapest point that meets the on-time target (and the cost cap, if any). When none does: the point with the most orders
    on time within the cap, and False."""
    allowed = [p for p in frontier.points if max_cost is None or p.outcome.extra_cost <= max_cost]
    if not allowed:
        allowed = [frontier.points[0]]
    meeting = [p for p in allowed if p.outcome.on_time_percent >= target_on_time_percent]
    if meeting:
        return min(meeting, key=lambda p: p.outcome.extra_cost), True
    return min(allowed, key=lambda p: (p.outcome.late_orders, p.outcome.extra_cost)), False
