"""Compare ordering policies on real demand, with real delivery-time spread, on weeks the policy was not tuned on.

Protocol (fixed before any policy was scored):
  items    a seeded random sample of M5 item-store series that sell between 1 and 20 units a day in the whole window
  window   the last 575 days of M5: 28 days of history for estimates, 365 days to TUNE on, then the last 182 days to TEST on
  lead     each item gets a usual lead time from {7, 14, 21, 28, 35, 42} days (an assumption, like the project's supplier lead times);
           a real order's journey time is that times a ratio drawn from real Olist deliveries
  scenes   'normal': ratios from ordinary weeks. 'disrupted': for orders placed in a four-week window of the test period, ratios come
           from the worst real slow period instead. Tuning only ever sees 'normal': a planner cannot tune on a disruption to come.
  runs     64 random lead-time draws per item and scene; every policy gets the SAME draws.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist

import duckdb
import numpy as np

from copilot.inventory.leadtimes import RatioPools
from copilot.inventory.sim import HISTORY_DAYS, REVIEW_DAYS, Costs, PolicyParams, simulate

WINDOW = 575
TUNE_DAYS = 365
TEST_DAYS = 182
LEAD_CHOICES = (7, 14, 21, 28, 35, 42)
Z_GRID = (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0)
Q_GRID = (0.0, 1.0, 2.0, 3.0, 4.0, 6.0, 8.0, 12.0, 16.0)
RUNS = 64
TUNE_RUNS = 24
DISRUPTION_START = 28  # day of the test window when the four-week disruption begins
DISRUPTION_DAYS = 28


@dataclass
class Item:
    id: str
    category: str
    price: float
    base_lead: int
    demand: np.ndarray  # daily units, WINDOW days (history first)


def load_items(clean_dir: Path, n: int, seed: int = 42) -> list[Item]:
    con = duckdb.connect()
    path = clean_dir / "demand_clean.parquet"
    last = con.execute(f"SELECT max(day_no) FROM read_parquet('{path}')").fetchone()[0]
    first = last - WINDOW + 1
    rows = con.execute(f"""
        SELECT id, any_value(cat_id), list(coalesce(sales, 0) ORDER BY day_no), avg(coalesce(sales, 0)),
               bool_or(is_prelaunch), count(*), arg_max(sell_price, day_no)
        FROM read_parquet('{path}') WHERE day_no >= {first} GROUP BY id""").fetchall()
    eligible = sorted(
        (r for r in rows if not r[4] and r[5] == WINDOW and 1.0 <= r[3] <= 20.0 and r[6] is not None and r[6] > 0),
        key=lambda r: r[0],
    )
    rng = np.random.default_rng(seed)
    picked = rng.choice(len(eligible), size=min(n, len(eligible)), replace=False)
    items = []
    for i in sorted(picked):
        sid, cat, series, _, _, _, price = eligible[i]
        items.append(Item(sid, cat, float(price), int(rng.choice(LEAD_CHOICES)), np.asarray(series, dtype=float)))
    return items


def textbook_params(item_costs: Costs, price: float, mu: float) -> tuple[float, float]:
    """z from the cost trade-off (critical ratio), q from the economic order quantity: no simulation, just the formulas."""
    h = price * item_costs.holding_rate_year / 365.0
    b = price * item_costs.backorder_rate_day
    z = NormalDist().inv_cdf(min(0.999, max(0.5, b / (b + h))))
    eoq = np.sqrt(2 * item_costs.order_cost * mu / h)
    return float(z), float(eoq / (mu * REVIEW_DAYS))


def draw_ratios(rng: np.random.Generator, pools: RatioPools, runs: int, days: int, disrupted: bool) -> np.ndarray:
    r = pools.sample(rng, "normal", (runs, days))
    if disrupted:
        a, b = DISRUPTION_START, DISRUPTION_START + DISRUPTION_DAYS
        r[:, a:b] = pools.sample(rng, "slow", (runs, b - a))
    return r


def tune(item: Item, pools: RatioPools, costs: Costs, aware: bool, seed: int) -> tuple[float, float]:
    """Pick (z, q) with the lowest average cost over the tuning year, by trying every pair in the grid."""
    grid = [(z, q) for z in Z_GRID for q in Q_GRID]
    z = np.repeat([g[0] for g in grid], TUNE_RUNS)
    q = np.repeat([g[1] for g in grid], TUNE_RUNS)
    params = PolicyParams.make(z, q, 1.0 if aware else 0.0)
    start = HISTORY_DAYS
    demand = item.demand[: HISTORY_DAYS + TUNE_DAYS]
    rng = np.random.default_rng(seed)
    one = draw_ratios(rng, pools, TUNE_RUNS, TUNE_DAYS, disrupted=False)
    ratios = np.tile(one, (len(grid), 1))  # the same draws for every setting
    out = simulate(demand, start, item.price, item.base_lead, ratios, params, costs)
    mean_cost = out["cost"].reshape(len(grid), TUNE_RUNS).mean(axis=1)
    best = int(np.argmin(mean_cost))
    return grid[best]


def evaluate_item(item: Item, pools: RatioPools, costs: Costs, seed: int) -> dict[str, dict[str, dict[str, float]]]:
    """For one item: {scene: {policy: {metric: mean over runs}}}."""
    start = WINDOW - TEST_DAYS
    mu_test_start = item.demand[start - HISTORY_DAYS:start].mean()
    z_t, q_t = textbook_params(costs, item.price, max(mu_test_start, 0.1))
    z_n, q_n = tune(item, pools, costs, aware=False, seed=seed)
    z_a, q_a = tune(item, pools, costs, aware=True, seed=seed)
    policies = {
        "MRP, lot for lot (order the shortfall every week, no buffer)": PolicyParams.make(0.0, 0.0, 0.0),
        "MRP with economic lots (no buffer)": PolicyParams.make(0.0, q_t, 0.0),
        "formulas (safety stock + EOQ)": PolicyParams.make(z_t, q_t, 0.0),
        "tuned on last year": PolicyParams.make(z_n, q_n, 0.0),
        "tuned + learns lead times": PolicyParams.make(z_a, q_a, 1.0),
    }
    result: dict[str, dict[str, dict[str, float]]] = {}
    for scene in ("normal", "disrupted"):
        rng = np.random.default_rng(seed + (1 if scene == "disrupted" else 0) + 7919)
        ratios = draw_ratios(rng, pools, RUNS, TEST_DAYS, disrupted=(scene == "disrupted"))
        result[scene] = {}
        for name, p in policies.items():
            params = PolicyParams.make(np.full(RUNS, p.z.item()), np.full(RUNS, p.q.item()), np.full(RUNS, p.aware.item()))
            out = simulate(item.demand, start, item.price, item.base_lead, ratios, params, costs)
            result[scene][name] = {k: float(v.mean()) for k, v in out.items() if k != "order_qty"}
    return result
