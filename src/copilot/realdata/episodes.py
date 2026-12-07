"""Find the slow periods in real delivery data, and say how slow.

Orders are grouped by the week they were PLACED. For each week: how many, the median days from purchase to delivery, the 90th
percentile, and the share delivered after the promised date. A week is SLOW when its median is at least SLOW_RATIO (1.3) times the
typical week (the median of the weekly medians); consecutive slow weeks form one episode. The threshold was fixed before the
episodes were listed. Weeks with fewer than MIN_ORDERS (200) orders are not judged: a handful of orders says nothing.

An episode is a measured fact about the data (when, how long, how much slower). WHY it happened is not in the data and is not
claimed here.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

SLOW_RATIO = 1.3
MIN_ORDERS = 200


@dataclass
class Episode:
    start: str  # first purchase week (Monday)
    end: str  # last purchase week (Monday)
    weeks: int
    peak_ratio: float  # slowest week's median relative to the typical week
    mean_ratio: float
    peak_median_days: float
    late_rate: float  # share delivered after the promised date, over the episode's orders
    orders: int


def weekly(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["week"] = d["purchase_ts"].dt.to_period("W-SUN").dt.start_time
    g = d.groupby("week")
    out = pd.DataFrame({
        "orders": g.size(),
        "median_days": g["total_days"].median(),
        "p90_days": g["total_days"].quantile(0.9),
        "late_rate": g["late"].mean(),
        "median_transit_days": g["transit_days"].median(),
    })
    return out[out["orders"] >= MIN_ORDERS]


def find_episodes(df: pd.DataFrame, slow_ratio: float = SLOW_RATIO) -> tuple[float, pd.DataFrame, list[Episode]]:
    """Returns (typical weekly median in days, the weekly table with a 'ratio' column, the episodes)."""
    w = weekly(df)
    typical = float(w["median_days"].median())
    w = w.assign(ratio=w["median_days"] / typical, slow=lambda x: x["median_days"] >= slow_ratio * typical)
    episodes: list[Episode] = []
    run: list[pd.Timestamp] = []
    weeks = list(w.index)

    def close():
        if not run:
            return
        sub = w.loc[run]
        orders = int(sub["orders"].sum())
        episodes.append(Episode(
            start=str(run[0].date()), end=str(run[-1].date()), weeks=len(run), peak_ratio=round(float(sub["ratio"].max()), 2),
            mean_ratio=round(float(sub["ratio"].mean()), 2), peak_median_days=round(float(sub["median_days"].max()), 1),
            late_rate=round(float((sub["late_rate"] * sub["orders"]).sum() / orders), 3), orders=orders,
        ))
        run.clear()

    for i, week in enumerate(weeks):
        consecutive = run and (week - run[-1]).days == 7
        if w.loc[week, "slow"]:
            if run and not consecutive:
                close()
            run.append(week)
        else:
            close()
    close()
    return typical, w, episodes
