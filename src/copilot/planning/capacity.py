"""Finite plant capacity: a booking sheet for work centres, a rough-cut load view and an overload report.

Capacity rules (kept deliberately simple, see LIMITATIONS.md):
* A resource offers `hours_per_day` hours on each of its working days. Its working days follow the dataset calendar, or are
  every day when there is no calendar. `closed_days` removes capacity on single days (maintenance).
* A made order needs `qty x hours_per_unit` hours. It takes free hours from its start day onwards, filling each working day
  before moving to the next, so one order can spread over several days.
* Orders are booked in earliest-need-date order. An order booked earlier is never bumped by one booked later.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from copilot.models import Dataset
from copilot.workdays import WorkCalendar

EPSILON = 1e-9
MAX_SEARCH_DAYS = 3650  # ten years: beyond this a resource is treated as having no capacity at all


class NoCapacity(ValueError):
    """A resource has work booked on it but never any free hours."""


class CapacityBook:
    """Hours already booked on each resource and day."""

    def __init__(self, ds: Dataset) -> None:
        self.resources = ds.resources
        self.calendar = ds.calendar or WorkCalendar(weekend=frozenset())
        self.used: dict[tuple[str, date], float] = {}

    def capacity_on(self, resource_id: str, day: date) -> float:
        resource = self.resources[resource_id]
        if not self.calendar.is_working(day) or day in resource.closed_days:
            return 0.0
        return resource.hours_per_day

    def allocate(self, resource_id: str, start: date, hours: float) -> date:
        """Book `hours` from `start` onwards in the first free hours; return the day the last hour is done."""
        if hours <= EPSILON:
            return start
        remaining = hours
        day = start
        last = start
        for _ in range(MAX_SEARCH_DAYS):
            free = self.capacity_on(resource_id, day) - self.used.get((resource_id, day), 0.0)
            if free > EPSILON:
                take = min(free, remaining)
                self.used[(resource_id, day)] = self.used.get((resource_id, day), 0.0) + take
                remaining -= take
                last = day
                if remaining <= EPSILON:
                    return last
            day += timedelta(days=1)
        raise NoCapacity(f"resource {resource_id} has no free capacity in the {MAX_SEARCH_DAYS} days after {start}")


@dataclass(frozen=True)
class LoadDay:
    resource_id: str
    day: date
    load_hours: float
    capacity_hours: float

    @property
    def overload_hours(self) -> float:
        return max(0.0, self.load_hours - self.capacity_hours)


def rough_cut_load(ds: Dataset, planned_orders, today: date | None = None) -> list[LoadDay]:
    """The load each resource would carry if capacity were infinite.

    Each made order's hours are spread evenly over the working days of its lead time, starting at its release date (or today,
    if that has passed). An order with a zero lead time lands on its release day. This is the planner's early warning:
    overload shows up here even when the finite schedule later absorbs it by delaying orders.
    """
    book = CapacityBook(ds)
    calendar = book.calendar
    today = today or ds.plan_start
    load: dict[tuple[str, date], float] = {}
    for po in planned_orders:
        if po.resource_id is None or po.hours <= EPSILON:
            continue
        start = calendar.start_on(max(po.release_date, today))
        days = _spread_days(po, start, calendar)
        for day in days:
            load[(po.resource_id, day)] = load.get((po.resource_id, day), 0.0) + po.hours / len(days)
    return [
        LoadDay(resource_id, day, round(hours, 6), book.capacity_on(resource_id, day))
        for (resource_id, day), hours in sorted(load.items())
    ]


def _spread_days(po, start: date, calendar: WorkCalendar) -> list[date]:
    if po.lead_time_unit == "working":
        count = max(1, po.lead_time_days)
        return calendar.working_days_from(start, count)
    count = max(1, po.lead_time_days)
    days = [start + timedelta(days=i) for i in range(count)]
    working = [d for d in days if calendar.is_working(d)]
    return working or [start]


def overloaded_days(loads: list[LoadDay]) -> list[LoadDay]:
    return [entry for entry in loads if entry.overload_hours > EPSILON]
