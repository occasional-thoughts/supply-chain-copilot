"""Rolling-origin evaluation with the statsforecast library, on the same windows as the project's own backtest.

`rolling_origin_backtest` (backtest.py) forecasts `horizon` weeks ahead from `n_origins` cut points `step` weeks apart, the last
one `horizon` weeks before the end of each series. statsforecast's `cross_validation(h, n_windows, step_size)` uses the same
cut points, so its Naive and WindowAverage must reproduce the project's naive and moving-average WAPE exactly. The tests and
the evaluation script both check that before any new method's number is believed.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import pandas as pd
from statsforecast import StatsForecast
from statsforecast.models import (
    ADIDA,
    IMAPA,
    TSB,
    AutoETS,
    CrostonClassic,
    CrostonSBA,
    Naive,
    SeasonalNaive,
    WindowAverage,
)

NAIVE = "naive"


def default_models() -> list:
    """Library methods, named so the report says what they are."""
    return [
        Naive(alias=NAIVE),
        WindowAverage(window_size=4, alias="window average (4 wk)"),
        SeasonalNaive(season_length=52, alias="seasonal naive (52 wk)"),
        AutoETS(season_length=1, alias="ETS (no season)"),
        CrostonClassic(alias="Croston"),
        CrostonSBA(alias="Croston SBA"),
        ADIDA(alias="ADIDA"),
        IMAPA(alias="IMAPA"),
        TSB(alpha_d=0.2, alpha_p=0.2, alias="TSB"),
    ]


def to_frame(series: dict[str, list[float]]) -> pd.DataFrame:
    """Long format: one row per series and week. Weeks are numbered 0, 1, 2, ... within each series."""
    ids = np.concatenate([[sid] * len(values) for sid, values in series.items()])
    weeks = np.concatenate([np.arange(len(values)) for values in series.values()])
    ys = np.concatenate([np.asarray(values, dtype=float) for values in series.values()])
    return pd.DataFrame({"unique_id": ids, "ds": weeks, "y": ys})


def cross_validate(
    series: dict[str, list[float]], models: list, horizon: int = 4, n_windows: int = 13, step: int = 4, n_jobs: int = -1
) -> pd.DataFrame:
    """Forecasts for every series, window and horizon step. Forecasts are floored at zero (demand cannot be negative)."""
    short = [sid for sid, v in series.items() if len(v) < horizon + step * (n_windows - 1) + 2]
    if short:
        raise ValueError(f"{len(short)} series are too short for {n_windows} windows, e.g. {short[0]}")
    sf = StatsForecast(models=models, freq=1, n_jobs=n_jobs)
    cv = sf.cross_validation(df=to_frame(series), h=horizon, step_size=step, n_windows=n_windows)
    for model in models:
        alias = getattr(model, "alias", None) or type(model).__name__
        if cv[alias].isna().any():
            # pandas sums skip NaN, so a missing forecast would quietly shrink the error. Stop instead.
            raise ValueError(f"{alias} produced {int(cv[alias].isna().sum())} missing forecasts (history too short for the method?)")
        cv[alias] = cv[alias].clip(lower=0.0)
    return cv.reset_index() if "unique_id" not in cv.columns else cv


@dataclass(frozen=True)
class Score:
    wape: float
    bias: float
    forecasts: int


def pooled(cv: pd.DataFrame, model: str, groups: pd.Series | None = None) -> dict[str, Score]:
    """Pooled WAPE and bias for the whole set, or per group (e.g. category) when `groups` maps series id to a label."""
    frame = cv[["unique_id", "y", model]].copy()
    frame["abs"] = (frame[model] - frame["y"]).abs()
    frame["err"] = frame[model] - frame["y"]
    key = frame["unique_id"].map(groups) if groups is not None else pd.Series("all", index=frame.index)
    out: dict[str, Score] = {}
    for label, part in frame.groupby(key):
        total = part["y"].sum()
        out[str(label)] = Score(
            wape=part["abs"].sum() / total if total else math.nan,
            bias=part["err"].sum() / total if total else math.nan,
            forecasts=len(part),
        )
    return out


def per_series_wape(cv: pd.DataFrame, model: str) -> pd.Series:
    """WAPE of each series (NaN where the series sold nothing in the test windows)."""
    grouped = cv.assign(abs_err=(cv[model] - cv["y"]).abs()).groupby("unique_id")
    total = grouped["y"].sum()
    return (grouped["abs_err"].sum() / total.where(total > 0)).rename(model)


def share_beating(cv: pd.DataFrame, model: str, baseline: str = NAIVE) -> float:
    """Share of series where `model` has a lower WAPE than the baseline (series with no demand in the test windows are left out)."""
    a, b = per_series_wape(cv, model), per_series_wape(cv, baseline)
    valid = a.notna() & b.notna()
    return float((a[valid] < b[valid]).mean()) if valid.any() else math.nan


def department_of(series_id: str) -> str:
    """'FOODS_3_090_CA_3_evaluation' -> 'FOODS_3'."""
    parts = series_id.split("_")
    return "_".join(parts[:2])
