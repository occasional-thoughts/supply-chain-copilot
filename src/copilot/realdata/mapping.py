"""Map real M5 demand onto the synthetic supply chain.

What becomes real: the demand history of the 40 finished products (weekly units for 156 weeks) and the customer orders
in the planning horizon (the real daily sales of the 26 weeks after that history, one order per item per day with sales,
the store as the customer). What stays synthetic: suppliers, ports, lead times, the bill of materials, stock and
open purchase orders (the generator builds them before it looks at demand).

Which series: a seeded random sample of 40 item-store series that have all 182 weeks and sell between 10 and 100 units a
week on average, the same scale as the synthetic products (so stock sizing and lead-time effects stay comparable to V1).
The sample is NOT chosen for being easy to forecast: most are intermittent, which is realistic.

Dates are shifted: real week k of the window becomes plan_start + 7k days. The planning engine does not use the calendar,
so the shift changes nothing it computes, but the dates are not the real dates.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb

from copilot.models import CustomerOrder
from copilot.realdata.weekly import weekly_series

HISTORY_WEEKS = 156
HORIZON_WEEKS = 26
WEEKLY_UNITS_RANGE = (10.0, 100.0)  # average units per week over the 182-week window


@dataclass(frozen=True)
class RealDemand:
    series_ids: list[str]              # M5 ids, in product order (FG-001 first)
    stores: list[str]                  # the customer of each series
    history: list[list[int]]           # weekly units, oldest first, HISTORY_WEEKS each
    daily: list[list[int]]             # units per day for the horizon, HORIZON_WEEKS * 7 each
    eligible: int                      # how many series the sample was drawn from

    def mapping(self) -> list[tuple[str, str]]:
        """(product id, M5 series id), for the mapping table in the documentation."""
        return [(f"FG-{n:03d}", sid) for n, sid in enumerate(self.series_ids, start=1)]


def build_real_demand(clean_dir: Path, n: int = 40, seed: int = 42) -> RealDemand:
    window = HISTORY_WEEKS + HORIZON_WEEKS
    series, _ = weekly_series(clean_dir, min_weeks=window)
    low, high = WEEKLY_UNITS_RANGE
    eligible = sorted(sid for sid, v in series.items() if low <= sum(v[-window:]) / window <= high)
    if len(eligible) < n:
        raise ValueError(f"only {len(eligible)} series qualify; need {n}")
    chosen = random.Random(seed).sample(eligible, n)

    con = duckdb.connect()
    path = clean_dir / "demand_clean.parquet"
    ids = ", ".join(f"'{s}'" for s in chosen)
    # the last full weeks of the data are the window; the last HORIZON_WEEKS of them are the planning horizon
    weeks = [r[0] for r in con.execute(f"""
        SELECT wm_yr_wk FROM (SELECT wm_yr_wk, count(*) AS d FROM read_parquet('{path}') WHERE id = '{chosen[0]}' GROUP BY 1)
        WHERE d = 7 ORDER BY wm_yr_wk""").fetchall()][-window:]
    horizon_weeks = weeks[-HORIZON_WEEKS:]
    rows = con.execute(f"""
        SELECT id, day_no, coalesce(sales, 0) FROM read_parquet('{path}')
        WHERE id IN ({ids}) AND wm_yr_wk IN ({', '.join(map(str, horizon_weeks))}) ORDER BY id, day_no""").fetchall()
    daily: dict[str, list[int]] = {sid: [] for sid in chosen}
    for sid, _, units in rows:
        daily[sid].append(int(units))
    stores = {r[0]: r[1] for r in con.execute(f"SELECT DISTINCT id, store_id FROM read_parquet('{path}') WHERE id IN ({ids})").fetchall()}
    for sid, days in daily.items():
        if len(days) != HORIZON_WEEKS * 7:
            raise ValueError(f"series {sid} has {len(days)} days in the horizon, expected {HORIZON_WEEKS * 7}")
    return RealDemand(
        series_ids=chosen,
        stores=[stores[s] for s in chosen],
        history=[[int(u) for u in series[s][-window:-HORIZON_WEEKS]] for s in chosen],
        daily=[daily[s] for s in chosen],
        eligible=len(eligible),
    )


def orders_from_real_demand(real: RealDemand, plan_start: date, min_lead_days: int = 5) -> list[CustomerOrder]:
    """One customer order per item per day with sales. Due dates start `min_lead_days` after plan_start, like the synthetic orders
    (demand due in the first days is moved to that day, not dropped)."""
    orders: list[CustomerOrder] = []
    counter = 0
    for n, (units, store) in enumerate(zip(real.daily, real.stores), start=1):
        for offset, qty in enumerate(units):
            if qty <= 0:
                continue
            counter += 1
            due = max(plan_start + timedelta(days=offset), plan_start + timedelta(days=min_lead_days))
            orders.append(CustomerOrder(id=f"SO-{counter:05d}", customer=store, item_id=f"FG-{n:03d}", qty=qty, due_date=due))
    orders.sort(key=lambda o: (o.due_date, o.id))
    return orders
