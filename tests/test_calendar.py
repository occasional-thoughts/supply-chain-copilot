"""Working-day calendar: examples for the rules, then properties that must hold for any calendar."""

from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from copilot.workdays import WorkCalendar

FRI, SAT, SUN, MON, TUE = date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 10), date(2027, 1, 11), date(2027, 1, 12)


def test_weekends_are_skipped_in_both_directions():
    cal = WorkCalendar()
    assert cal.add_working_days(FRI, 1) == MON
    assert cal.add_working_days(FRI, 3) == date(2027, 1, 13)
    assert cal.subtract_working_days(MON, 1) == FRI
    assert cal.subtract_working_days(TUE, 2) == FRI


def test_zero_working_days_changes_nothing():
    cal = WorkCalendar()
    assert cal.add_working_days(SAT, 0) == SAT and cal.subtract_working_days(SAT, 0) == SAT


def test_a_holiday_is_skipped_like_a_weekend():
    cal = WorkCalendar(holidays=frozenset({MON}))
    assert cal.add_working_days(FRI, 1) == TUE
    assert cal.subtract_working_days(TUE, 1) == FRI


def test_a_holiday_on_the_due_date_moves_the_ready_date_back():
    cal = WorkCalendar(holidays=frozenset({MON}))
    assert cal.ready_by(MON) == FRI and cal.start_on(MON) == TUE


def test_a_different_weekend_is_respected():
    cal = WorkCalendar(weekend=frozenset({4, 5}))  # Friday and Saturday off
    assert not cal.is_working(FRI) and cal.is_working(SUN)
    assert cal.add_working_days(date(2027, 1, 7), 1) == SUN  # Thursday + 1 working day


def test_a_calendar_with_no_working_day_is_refused():
    with pytest.raises(ValueError, match="at least one working"):
        WorkCalendar(weekend=frozenset(range(7)))
    with pytest.raises(ValueError, match="0 \\(Monday\\)"):
        WorkCalendar(weekend=frozenset({7}))


def test_negative_counts_are_refused():
    with pytest.raises(ValueError):
        WorkCalendar().add_working_days(MON, -1)
    with pytest.raises(ValueError):
        WorkCalendar().subtract_working_days(MON, -1)


def test_working_days_between_counts_the_start_but_not_the_end():
    cal = WorkCalendar()
    assert cal.working_days_between(FRI, TUE) == 2          # Friday and Monday
    assert cal.working_days_between(SAT, SUN) == 0
    assert cal.working_days_between(MON, MON) == 0


def test_working_days_from_lists_the_next_working_days():
    assert WorkCalendar().working_days_from(SAT, 3) == [MON, TUE, date(2027, 1, 13)]


# ---- properties, for any weekend and any set of holidays ------------------------------------------------------------

days = st.dates(min_value=date(2026, 1, 1), max_value=date(2029, 12, 31))
calendars = st.builds(
    WorkCalendar,
    weekend=st.frozensets(st.integers(0, 6), max_size=6),
    holidays=st.frozensets(days, max_size=40),
)
counts = st.integers(0, 60)


@given(calendars, days, counts)
@settings(max_examples=200, deadline=None)
def test_add_lands_on_a_working_day_after_exactly_n_working_days(cal, day, n):
    result = cal.add_working_days(day, n)
    assert result >= day
    if n > 0:
        assert cal.is_working(result)
        assert cal.working_days_between(day + timedelta(days=1), result + timedelta(days=1)) == n


@given(calendars, days, counts, counts)
@settings(max_examples=200, deadline=None)
def test_more_working_days_never_arrive_earlier(cal, day, n, m):
    low, high = sorted((n, m))
    assert cal.add_working_days(day, low) <= cal.add_working_days(day, high)
    assert cal.subtract_working_days(day, low) >= cal.subtract_working_days(day, high)


@given(calendars, days, counts)
@settings(max_examples=200, deadline=None)
def test_forward_undoes_backward_on_a_working_day(cal, day, n):
    working = cal.start_on(day)
    assert cal.add_working_days(cal.subtract_working_days(working, n), n) == working


@given(calendars, days, counts)
@settings(max_examples=200, deadline=None)
def test_release_then_receipt_never_overshoots_the_due_date(cal, due, n):
    """The convention the engine relies on: release = n working days before the ready-by day; receipt = n working days after release."""
    release = cal.subtract_working_days(cal.ready_by(due), n)
    assert cal.add_working_days(cal.start_on(release), n) <= due or n == 0 and cal.start_on(release) <= due or not cal.is_working(release) and n > 0


@given(calendars, days)
def test_start_on_and_ready_by_return_working_days_and_move_the_right_way(cal, day):
    assert cal.is_working(cal.start_on(day)) and cal.start_on(day) >= day
    assert cal.is_working(cal.ready_by(day)) and cal.ready_by(day) <= day
