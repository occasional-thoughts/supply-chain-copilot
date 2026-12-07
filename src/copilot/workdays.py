"""Working-day calendars: weekends and holidays, and counting lead times in working days.

Conventions (chosen so that release and receipt dates always agree):
* `add_working_days(d, n)` is the date n working days AFTER d. d itself is not counted. n = 0 returns d unchanged.
* `subtract_working_days(d, n)` is the date n working days BEFORE d.
* A requirement due on a non-working day must really be ready on the previous working day (`ready_by`), and work can only
  start on a working day (`start_on`). With those two rules, release = subtract(ready_by(need), n) and receipt = add(start_on(start), n)
  give receipt <= need whenever the start is the release date.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

MONDAY_TO_FRIDAY_OFF = frozenset({5, 6})  # Saturday, Sunday (Monday is 0)


@dataclass(frozen=True)
class WorkCalendar:
    weekend: frozenset[int] = MONDAY_TO_FRIDAY_OFF
    holidays: frozenset[date] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not all(0 <= d <= 6 for d in self.weekend):
            raise ValueError("weekend days must be 0 (Monday) to 6 (Sunday)")
        if len(self.weekend) >= 7:
            raise ValueError("a calendar needs at least one working weekday")

    def is_working(self, day: date) -> bool:
        return day.weekday() not in self.weekend and day not in self.holidays

    def start_on(self, day: date) -> date:
        """`day` if it is a working day, otherwise the next working day."""
        while not self.is_working(day):
            day += timedelta(days=1)
        return day

    def ready_by(self, day: date) -> date:
        """`day` if it is a working day, otherwise the previous working day."""
        while not self.is_working(day):
            day -= timedelta(days=1)
        return day

    def add_working_days(self, day: date, n: int) -> date:
        if n < 0:
            raise ValueError("n must not be negative")
        while n > 0:
            day += timedelta(days=1)
            if self.is_working(day):
                n -= 1
        return day

    def subtract_working_days(self, day: date, n: int) -> date:
        if n < 0:
            raise ValueError("n must not be negative")
        while n > 0:
            day -= timedelta(days=1)
            if self.is_working(day):
                n -= 1
        return day

    def working_days_between(self, start: date, end: date) -> int:
        """Working days in [start, end): start counts, end does not."""
        return sum(1 for i in range((end - start).days) if self.is_working(start + timedelta(days=i)))

    def working_days_from(self, start: date, count: int) -> list[date]:
        """The first `count` working days on or after `start`."""
        days: list[date] = []
        day = start
        while len(days) < count:
            if self.is_working(day):
                days.append(day)
            day += timedelta(days=1)
        return days
