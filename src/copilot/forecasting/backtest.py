"""Backtesting: how good would each method have been on data it had not seen?

Rolling-origin evaluation
-------------------------
We pretend to stand at several points in the past (the "origins"). At each one
we give a method only the history up to that point, ask for the next few weeks,
and compare with what really happened. Because the method never sees the weeks
it is scored on, and time only moves forward, the score is honest.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from copilot.forecasting.metrics import bias, wape

Method = Callable[[list[float], int], list[float]]


@dataclass
class MethodScore:
    wape: float                        # overall: all items, all origins pooled
    bias: float                        # positive = forecasts too high on average
    per_item_wape: dict[str, float]    # one number per item
    forecasts_scored: int              # how many (item, week) forecasts were scored


def origins(n_points: int, horizon: int, n_origins: int, step: int) -> list[int]:
    """Training-set sizes to evaluate at, ending as late as the data allows."""
    last = n_points - horizon
    first = last - step * (n_origins - 1)
    if first <= 0:
        raise ValueError("not enough history for that many origins")
    return [first + step * k for k in range(n_origins)]


def rolling_origin_backtest(
    series: dict[str, list[float]],
    methods: dict[str, Method],
    horizon: int = 4,
    n_origins: int = 13,
    step: int = 4,
) -> dict[str, MethodScore]:
    results: dict[str, MethodScore] = {}
    for name, method in methods.items():
        all_actual: list[float] = []
        all_forecast: list[float] = []
        per_item: dict[str, float] = {}
        for item_id, values in series.items():
            item_actual: list[float] = []
            item_forecast: list[float] = []
            for cut in origins(len(values), horizon, n_origins, step):
                forecast = method(values[:cut], horizon)  # only data before the cut
                item_forecast.extend(forecast)
                item_actual.extend(values[cut : cut + horizon])
            per_item[item_id] = wape(item_actual, item_forecast)
            all_actual.extend(item_actual)
            all_forecast.extend(item_forecast)
        results[name] = MethodScore(
            wape=wape(all_actual, all_forecast),
            bias=bias(all_actual, all_forecast),
            per_item_wape=per_item,
            forecasts_scored=len(all_actual),
        )
    return results
