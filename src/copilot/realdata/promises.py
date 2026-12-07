"""How good is a delivery-date promise? Real orders, scored on orders the method had not seen.

A shop shows the customer a delivery date when the order is placed. That is a forecast of a lead time, and it can be scored:
did the parcel arrive by the promised date (COVERAGE), and how many days of padding did that cost (PROMISE LENGTH)? A promise of
"within a year" has perfect coverage and is useless, so the two numbers are always read together.

Three ways to make the promise are compared, all for the same orders:

  shop           the date Olist's shop actually showed (estimated delivery date).
  static route   the q-quantile of total delivery days for the seller-state to customer-state route, learned once from orders
                 delivered before the test period starts, and never updated.
  rolling route  the q-quantile of the same route over orders delivered in the last WINDOW_DAYS days BEFORE the new order was
                 placed. It adapts to slow periods, but only as fast as parcels from the slow period arrive (that delay is real:
                 a parcel placed today is not delivered until days from now, so a slowdown is visible late).

Choices made BEFORE any method was scored, and not changed afterwards:
  q = 0.90 (the main result) and 0.95 (also shown); WINDOW_DAYS = 28; at least MIN_OBS = 30 orders to trust a group (otherwise
  fall back from route, to the customer state, to everything); training = orders delivered before 2018-01-01; test = orders
  placed 2018-01-01 to 2018-08-31; only single-seller orders (a route is ambiguous otherwise).

No look-ahead: a rolling promise for an order uses only orders whose delivery time is earlier than that order's purchase time.
tests/test_promises.py checks this by deleting the future from the table and getting the same promise.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

QUANTILES = (0.90, 0.95)
WINDOW_DAYS = 28
MIN_OBS = 30
TRAIN_END = pd.Timestamp("2018-01-01")  # training = delivered before this
TEST_START = pd.Timestamp("2018-01-01")
TEST_END = pd.Timestamp("2018-09-01")  # exclusive


@dataclass
class Promise:
    """Promised days for each test order (a Series indexed like the test table) and how it was formed."""
    days: pd.Series
    level: pd.Series  # 'route', 'state' or 'all': which group the number came from


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    d = df[df["n_sellers"] == 1].copy()
    d["route"] = d["seller_state"] + ">" + d["customer_state"]
    d["delivered_day"] = (d["delivered_ts"] - pd.Timestamp("2000-01-01")) / pd.Timedelta(days=1)
    d["purchase_day"] = (d["purchase_ts"] - pd.Timestamp("2000-01-01")) / pd.Timedelta(days=1)
    return d.sort_values("delivered_ts", kind="stable")


def test_orders(df: pd.DataFrame) -> pd.DataFrame:
    d = _clean(df)
    return d[(d["purchase_ts"] >= TEST_START) & (d["purchase_ts"] < TEST_END)].sort_values("purchase_ts", kind="stable")


def static_promise(df: pd.DataFrame, q: float, min_obs: int = MIN_OBS) -> Promise:
    """One number per route from the training orders; falls back to the customer state, then to everyone."""
    d = _clean(df)
    train = d[d["delivered_ts"] < TRAIN_END]
    test = d[(d["purchase_ts"] >= TEST_START) & (d["purchase_ts"] < TEST_END)]
    by_route = train.groupby("route")["total_days"].agg(["size", lambda s: np.quantile(s, q, method="higher")]).set_axis(["n", "q"], axis=1)
    by_state = train.groupby("customer_state")["total_days"].agg(["size", lambda s: np.quantile(s, q, method="higher")]).set_axis(["n", "q"], axis=1)
    overall = float(np.quantile(train["total_days"], q, method="higher"))
    days, level = [], []
    for route, state in zip(test["route"], test["customer_state"]):
        if route in by_route.index and by_route.loc[route, "n"] >= min_obs:
            days.append(by_route.loc[route, "q"]); level.append("route")
        elif state in by_state.index and by_state.loc[state, "n"] >= min_obs:
            days.append(by_state.loc[state, "q"]); level.append("state")
        else:
            days.append(overall); level.append("all")
    idx = test.index
    return Promise(pd.Series(days, index=idx), pd.Series(level, index=idx))


def rolling_promise(df: pd.DataFrame, q: float, window_days: int = WINDOW_DAYS, min_obs: int = MIN_OBS) -> Promise:
    """For every test order: the q-quantile of total days of orders delivered in [purchase - window, purchase)."""
    d = _clean(df)
    test = d[(d["purchase_ts"] >= TEST_START) & (d["purchase_ts"] < TEST_END)].sort_values("purchase_ts", kind="stable")
    groups = {
        "route": {k: (g["delivered_day"].to_numpy(), g["total_days"].to_numpy()) for k, g in d.groupby("route")},
        "state": {k: (g["delivered_day"].to_numpy(), g["total_days"].to_numpy()) for k, g in d.groupby("customer_state")},
        "all": {"": (d["delivered_day"].to_numpy(), d["total_days"].to_numpy())},
    }

    def window(level: str, key: str, purchase: float):
        times, values = groups[level].get(key, (np.empty(0), np.empty(0)))
        lo = np.searchsorted(times, purchase - window_days, side="left")
        hi = np.searchsorted(times, purchase, side="left")  # strictly before the purchase: no look-ahead
        return values[lo:hi]

    days, level_used = [], []
    for route, state, purchase in zip(test["route"], test["customer_state"], test["purchase_day"]):
        for level, key in (("route", route), ("state", state), ("all", "")):
            v = window(level, key, purchase)
            if len(v) >= min_obs or level == "all":
                days.append(float(np.quantile(v, q, method="higher")) if len(v) else np.nan)
                level_used.append(level)
                break
    return Promise(pd.Series(days, index=test.index), pd.Series(level_used, index=test.index))


def score(test: pd.DataFrame, promised_days: pd.Series | None = None, *, own_estimate: bool = False) -> pd.DataFrame:
    """One row per order: promised date, whether it arrived by then, and promise length in calendar days.

    A promise of N days means the date purchase_date + ceil(N) days (the same way the shop's own date is a calendar date)."""
    out = pd.DataFrame(index=test.index)
    purchase_day = test["purchase_ts"].dt.normalize()
    if own_estimate:
        promised_date = test["estimated_ts"].dt.normalize()
    else:
        promised_date = purchase_day + pd.to_timedelta(np.ceil(promised_days.reindex(test.index)), unit="D")
    out["promised_days"] = (promised_date - purchase_day).dt.days
    out["on_time"] = test["delivered_ts"].dt.normalize() <= promised_date
    out["actual_days"] = (test["delivered_ts"].dt.normalize() - purchase_day).dt.days
    out["month"] = test["purchase_ts"].dt.strftime("%Y-%m")
    return out


def summarise(scored: pd.DataFrame) -> dict:
    return {
        "orders": int(len(scored)),
        "coverage": float(scored["on_time"].mean()),
        "mean_promise_days": float(scored["promised_days"].mean()),
        "median_promise_days": float(scored["promised_days"].median()),
        "mean_padding_days_when_on_time": float((scored["promised_days"] - scored["actual_days"])[scored["on_time"]].mean()),
    }


def compare(df: pd.DataFrame) -> dict:
    """Run every method on the test orders. Returns {method name: scored table}."""
    test = test_orders(df)
    results = {"shop's own date": score(test, own_estimate=True)}
    for q in QUANTILES:
        label = f"{int(q * 100)}%"
        results[f"static route, {label}"] = score(test, static_promise(df, q).days)
        results[f"rolling route, {label}"] = score(test, rolling_promise(df, q).days)
    return results
