"""Forecast error measures."""

from __future__ import annotations

import math


def wape(actual: list[float], forecast: list[float]) -> float:
    """Weighted absolute percentage error: total absolute error / total actual demand.

    0.20 means "we were off by 20% of total demand". Unlike plain percentage
    error, it does not blow up when a single week has tiny demand.
    Returns NaN if the actual demand adds up to zero.
    """
    _same_length(actual, forecast)
    total_actual = sum(actual)
    if total_actual == 0:
        return math.nan
    return sum(abs(a - f) for a, f in zip(actual, forecast)) / total_actual


def bias(actual: list[float], forecast: list[float]) -> float:
    """Average over- or under-forecast as a share of demand. Positive = forecast too high."""
    _same_length(actual, forecast)
    total_actual = sum(actual)
    if total_actual == 0:
        return math.nan
    return sum(f - a for a, f in zip(actual, forecast)) / total_actual


def _same_length(actual: list[float], forecast: list[float]) -> None:
    if len(actual) != len(forecast):
        raise ValueError("actual and forecast must be the same length")
    if not actual:
        raise ValueError("cannot score an empty forecast")
