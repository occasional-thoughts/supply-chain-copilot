"""Opt-in version 2 week 2 features for the synthetic dataset: working-day calendar, plant capacity, second suppliers.

None of this is real data. The holidays are illustrative dates, the hours per unit and the capacity are invented, and the
alternate suppliers are made up. The point is to exercise the engine's new rules on the same structure as version 1. A dataset
that never calls these functions is exactly the version 1 dataset.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from copilot.models import Dataset, Item, ItemKind, Resource
from copilot.planning.engine import plan
from copilot.workdays import WorkCalendar

# Illustrative closures inside the 26-week horizon starting 4 Jan 2027 (not an official holiday list).
ILLUSTRATIVE_HOLIDAYS = frozenset({date(2027, 1, 26), date(2027, 3, 22), date(2027, 4, 14), date(2027, 5, 1)})
HOURS_PER_UNIT = {ItemKind.FINISHED: 0.10, ItemKind.SUBASSEMBLY: 0.06}


def with_working_days(ds: Dataset, holidays: frozenset[date] = ILLUSTRATIVE_HOLIDAYS) -> Dataset:
    """Count the lead times of made items (finished goods and subassemblies) in working days, Monday to Friday."""
    items = {
        i.id: replace(i, lead_time_unit="working") if i.kind is not ItemKind.RAW else i for i in ds.items.values()
    }
    return replace(ds, items=items, calendar=WorkCalendar(holidays=holidays))


def with_capacity(ds: Dataset, utilisation: float = 0.85) -> Dataset:
    """Add two work centres (one for finished goods, one for subassemblies) sized so the average load is `utilisation`.

    The load is measured from the plan with infinite capacity: total hours over the days the plan needs them, divided by
    `utilisation`. Peaks above the average are what overload the line. Lower utilisation means more spare capacity.
    """
    if not 0 < utilisation:
        raise ValueError("utilisation must be positive")
    lines = {ItemKind.FINISHED: "LINE-FG", ItemKind.SUBASSEMBLY: "LINE-SA"}
    items = {
        i.id: replace(i, resource_id=lines[i.kind], hours_per_unit=HOURS_PER_UNIT[i.kind]) if i.kind in lines else i
        for i in ds.items.values()
    }
    trial = replace(ds, items=items, resources={line: Resource(line, line, 1e9) for line in lines.values()})
    result = plan(trial)
    hours: dict[str, float] = {line: 0.0 for line in lines.values()}
    for po in result.planned_orders:
        if po.resource_id:
            hours[po.resource_id] += po.hours
    calendar = ds.calendar or WorkCalendar(weekend=frozenset())
    first = min((po.start_date for po in result.planned_orders if po.start_date), default=ds.plan_start)
    last = max((po.receipt_date for po in result.planned_orders if po.receipt_date), default=ds.plan_start)
    open_days = max(1, calendar.working_days_between(first, last))
    resources = {
        line: Resource(line, line, round(total / open_days / utilisation, 3)) for line, total in hours.items()
    }
    return replace(ds, items=items, resources=resources)


def with_alternate_suppliers(ds: Dataset, ports: tuple[str, ...] = ("Chennai",), split_share: float = 0.7, split_min_qty: int = 200) -> Dataset:
    """Give every raw material whose primary supplier is at one of `ports` a second supplier at a different Indian port.

    The alternate is the next supplier in the list that ships from another port and is in India; its lead time is its own
    typical lead time plus three days (a slower, less familiar route). With split_share below 1, orders of at least
    `split_min_qty` units are split between the two. The numbers are invented.
    """
    wanted = {p.lower() for p in ports}
    pool = [s for s in ds.suppliers.values() if s.country == "India" and s.port.lower() not in wanted]
    if not pool:
        raise ValueError("no supplier outside the given ports to use as an alternate")
    items: dict[str, Item] = {}
    for i in ds.items.values():
        if i.kind is ItemKind.RAW and i.supplier_id and ds.suppliers[i.supplier_id].port.lower() in wanted:
            alternate = pool[sum(map(ord, i.id)) % len(pool)]
            i = replace(i, alternate_supplier_id=alternate.id, alternate_lead_time_days=alternate.lead_time_days + 3,
                        split_share=split_share, split_min_qty=split_min_qty)
        items[i.id] = i
    return replace(ds, items=items)
