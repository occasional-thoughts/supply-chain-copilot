"""Forecasting methods, written from scratch in plain Python.

Every method has the same shape:  method(history, horizon) -> list of forecasts
`history` is a list of weekly demand numbers, oldest first. `horizon` is how
many weeks ahead to forecast. This shared shape lets the backtest compare
methods fairly.
"""

from __future__ import annotations

from itertools import product

WEEKS_PER_YEAR = 52


def naive(history: list[float], horizon: int) -> list[float]:
    """Forecast = the last value we saw. The simplest possible baseline."""
    _require(history, 1)
    return [float(history[-1])] * horizon


def moving_average(history: list[float], horizon: int, window: int = 4) -> list[float]:
    """Forecast = the average of the last `window` weeks."""
    _require(history, 1)
    recent = history[-window:]
    return [sum(recent) / len(recent)] * horizon


def seasonal_naive(history: list[float], horizon: int, period: int = WEEKS_PER_YEAR) -> list[float]:
    """Forecast = what happened in the same week one season (a year) ago."""
    _require(history, period)
    start = len(history) - period
    return [float(history[start + (step % period)]) for step in range(horizon)]


def holt_winters(
    history: list[float],
    horizon: int,
    period: int = WEEKS_PER_YEAR,
    alpha: float | None = None,
    beta: float | None = None,
    gamma: float | None = None,
) -> list[float]:
    """Holt-Winters (additive): tracks a level, a trend and a repeating seasonal pattern.

    alpha, beta and gamma say how fast the level, trend and seasonal pattern
    adapt to new data (0 = never change, 1 = copy the newest value). If they are
    not given, the best combination is found by trying a small grid of values
    and keeping the one with the smallest one-step-ahead errors on the history.
    """
    _require(history, 2 * period)
    if alpha is None or beta is None or gamma is None:
        alpha, beta, gamma = fit_holt_winters(history, period)
    level, trend, seasonal, _ = _run(history, period, alpha, beta, gamma)
    n = len(history)
    forecasts = []
    for step in range(1, horizon + 1):
        value = level + step * trend + seasonal[(n - 1 + step) % period]
        forecasts.append(max(0.0, value))  # demand cannot be negative
    return forecasts


_ALPHAS = (0.05, 0.1, 0.2, 0.4)
_BETAS = (0.0, 0.01, 0.05)
_GAMMAS = (0.05, 0.1, 0.3)


def fit_holt_winters(history: list[float], period: int = WEEKS_PER_YEAR) -> tuple[float, float, float]:
    """Pick alpha, beta, gamma with the smallest squared one-step-ahead error."""
    _require(history, 2 * period)
    best: tuple[float, tuple[float, float, float]] | None = None
    for alpha, beta, gamma in product(_ALPHAS, _BETAS, _GAMMAS):
        sse = _run(history, period, alpha, beta, gamma)[3]
        if best is None or sse < best[0]:
            best = (sse, (alpha, beta, gamma))
    assert best is not None
    return best[1]


def _run(
    y: list[float], m: int, alpha: float, beta: float, gamma: float
) -> tuple[float, float, list[float], float]:
    """Run the Holt-Winters updates over the history.

    Returns the final level, final trend, the seasonal pattern (indexed by
    position in the season) and the sum of squared one-step-ahead errors.

    The first season is used to set the starting state; learning then runs
    from the second season onwards.
    """
    first = sum(y[:m]) / m
    second = sum(y[m : 2 * m]) / m
    trend = (second - first) / m
    # Level at the end of the first season: the first season's average sits at its
    # middle, so move forward by half a season along the trend.
    level = first + trend * (m - 1) / 2
    # Seasonal effect = how far each week sits above or below the trend line.
    seasonal = [y[i] - (first + trend * (i - (m - 1) / 2)) for i in range(m)]

    sse = 0.0
    for t in range(m, len(y)):
        slot = t % m
        predicted = level + trend + seasonal[slot]
        error = y[t] - predicted
        sse += error * error
        new_level = alpha * (y[t] - seasonal[slot]) + (1 - alpha) * (level + trend)
        trend = beta * (new_level - level) + (1 - beta) * trend
        seasonal[slot] = gamma * (y[t] - new_level) + (1 - gamma) * seasonal[slot]
        level = new_level
    return level, trend, seasonal, sse


def _require(history: list[float], minimum: int) -> None:
    if len(history) < minimum:
        raise ValueError(f"need at least {minimum} weeks of history, got {len(history)}")
