"""Delivery-time spread from real orders (Olist), reused as a SHAPE for any lane.

A real parcel's journey time divided by the usual journey time on its route is a pure ratio: 1.0 is a normal delivery, 2.0 took twice as
long as usual. Collecting these ratios gives the real shape of delivery-time risk (most near 1, a long tail of very late ones) without
saying anything about how long any particular supplier takes. The scale (the usual lead time) is an assumption set per item.

Two pools: ratios from ordinary weeks, and ratios from the worst slow period in the data (found by `copilot.realdata.episodes`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from copilot.realdata import episodes as E

MIN_ROUTE_ORDERS = 30
RATIO_CAP = 6.0  # a parcel 6x its usual time is kept as 6x; beyond that is capped (a handful of rows)


@dataclass
class RatioPools:
    normal: np.ndarray
    slow: np.ndarray
    slow_period: tuple[str, str]
    summary: dict

    def sample(self, rng: np.random.Generator, regime: str, size) -> np.ndarray:
        pool = self.slow if regime == "slow" else self.normal
        return rng.choice(pool, size=size, replace=True)


def build_pools(deliveries: pd.DataFrame) -> RatioPools:
    d = deliveries[deliveries["n_sellers"] == 1].copy()
    d["route"] = d["seller_state"] + ">" + d["customer_state"]
    counts = d.groupby("route")["total_days"].transform("size")
    d = d[counts >= MIN_ROUTE_ORDERS]
    d["ratio"] = (d["total_days"] / d.groupby("route")["total_days"].transform("median")).clip(upper=RATIO_CAP)
    _, _, eps = E.find_episodes(deliveries)
    big = max((e for e in eps if e.orders >= 1000), key=lambda e: e.weeks * e.mean_ratio)
    week = d["purchase_ts"].dt.to_period("W-SUN").dt.start_time
    start, end = pd.Timestamp(big.start), pd.Timestamp(big.end)
    in_slow = (week >= start) & (week <= end)
    in_any_episode = pd.Series(False, index=d.index)
    for e in eps:
        in_any_episode |= (week >= pd.Timestamp(e.start)) & (week <= pd.Timestamp(e.end))
    normal = d.loc[~in_any_episode, "ratio"].to_numpy()
    slow = d.loc[in_slow, "ratio"].to_numpy()
    q = lambda a, p: float(np.quantile(a, p))  # noqa: E731
    summary = {
        "normal_orders": len(normal), "slow_orders": len(slow),
        "normal_mean": float(normal.mean()), "normal_p90": q(normal, 0.9), "normal_p99": q(normal, 0.99),
        "slow_mean": float(slow.mean()), "slow_p90": q(slow, 0.9), "slow_p99": q(slow, 0.99),
    }
    return RatioPools(normal, slow, (big.start, big.end), summary)
