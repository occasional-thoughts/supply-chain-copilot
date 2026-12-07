"""A day-by-day simulator for one item: stock, orders on the way, customers' demand, and what all of it costs.

The rules, in plain words
-------------------------
Every day: parcels that were due today arrive; any customers still waiting from before are served first; today's demand is served from
what is on the shelf; what cannot be served waits as a BACKLOG (the customer is late, not lost). At the end of the day the shelf and
the backlog are charged. Every REVIEW days (weekly) the policy may place one order. The order arrives after a lead time that is
random: the item's usual lead time multiplied by a ratio drawn from real delivery data.

Costs (all per item, in the item's own price units; the rates are ASSUMPTIONS, stated in Costs and varied in the sensitivity run):
  holding    on-hand units x price x holding_rate_year / 365        money tied up in stock, and space
  ordering   a fixed amount for every order placed                  paperwork, handling, a shipment
  lateness   backlog units x price x backorder_rate_day             a late customer, per unit per day

Many runs are done at once: every run is a row of the arrays, so the same item can be played with different lead-time draws and
different policy settings in one go. Policies share the same lead-time draws ("common random numbers"), so differences between
them are not luck.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

REVIEW_DAYS = 7
HISTORY_DAYS = 28  # demand history a policy may look at (trailing window)
LT_ALPHA = 0.2  # how fast the lead-time estimate follows what actually arrives


@dataclass(frozen=True)
class Costs:
    holding_rate_year: float = 0.25  # capital cost plus storage, as a share of the item's price per year
    order_cost: float = 25.0  # fixed cost of placing one order
    backorder_rate_day: float = 0.02  # cost of one unit being late for one day, as a share of its price


@dataclass(frozen=True)
class PolicyParams:
    """One row per run. z: safety multiplier. q: when an order is placed, add q weeks of demand on top, so orders are
    bigger and less frequent (0 = just top up to the reorder point). aware: 1 = use the lead times actually observed, 0 = trust the nominal lead time."""
    z: np.ndarray
    q: np.ndarray
    aware: np.ndarray

    @staticmethod
    def make(z, q, aware) -> "PolicyParams":
        z, q, aware = (np.asarray(a, dtype=float) for a in np.broadcast_arrays(z, q, aware))
        return PolicyParams(z, q, aware)

    def __len__(self) -> int:
        return len(self.z)


def simulate(
    demand: np.ndarray,
    start: int,
    price: float,
    base_lead: int,
    ratios: np.ndarray,
    params: PolicyParams,
    costs: Costs = Costs(),
    review: int = REVIEW_DAYS,
) -> dict[str, np.ndarray]:
    """Play days start..len(demand)-1. `ratios` is (runs, days): the lead-time ratio an order placed on each day will get.

    Returns arrays with one value per run: total cost and its three parts, fill rate (share of demand served the day it came),
    average units on the shelf, and orders placed."""
    runs, days = len(params), len(demand) - start
    assert ratios.shape == (runs, days) and start >= HISTORY_DAYS
    h_day = price * costs.holding_rate_year / 365.0
    b_day = price * costs.backorder_rate_day
    lead = np.maximum(1, np.rint(base_lead * ratios)).astype(np.int64)  # days until an order placed on day k arrives
    horizon = days + int(lead.max()) + 2
    qty_buf = np.zeros((runs, horizon))
    ltq_buf = np.zeros((runs, horizon))  # quantity-weighted lead time of what arrives that day
    idx = np.arange(runs)

    mu0 = demand[start - HISTORY_DAYS:start].mean()
    on_hand = np.full(runs, np.ceil(mu0 * (base_lead + review)))  # everyone starts with the same stock: a cycle's worth of demand
    backlog = np.zeros(runs)
    pipeline = np.zeros(runs)
    lt_est = np.full(runs, float(base_lead))
    lt_var = np.zeros(runs)
    hold = np.zeros(runs); late = np.zeros(runs); n_orders = np.zeros(runs)
    sold_now = np.zeros(runs); shelf_days = np.zeros(runs)
    order_qty = np.zeros((runs, days))

    for k in range(days):
        t = start + k
        arrived = qty_buf[:, k]
        got = arrived > 0
        if got.any():
            obs = np.where(got, ltq_buf[:, k] / np.where(got, arrived, 1.0), 0.0)
            lt_var = np.where(got, (1 - LT_ALPHA) * (lt_var + LT_ALPHA * (obs - lt_est) ** 2), lt_var)
            lt_est = np.where(got, (1 - LT_ALPHA) * lt_est + LT_ALPHA * obs, lt_est)
        on_hand = on_hand + arrived
        pipeline = pipeline - arrived
        clear = np.minimum(on_hand, backlog)
        on_hand -= clear; backlog -= clear
        d = demand[t]
        sold = np.minimum(on_hand, d)
        on_hand -= sold; backlog += d - sold; sold_now += sold
        hold += on_hand * h_day
        late += backlog * b_day
        shelf_days += on_hand

        if k % review == 0 and k < days - 1:
            window = demand[t - HISTORY_DAYS + 1:t + 1]
            mu, sd = window.mean(), window.std(ddof=1)
            l_hat = np.where(params.aware > 0, lt_est, float(base_lead))
            cover = l_hat + review
            reorder_point = mu * cover + params.z * np.sqrt(cover * sd ** 2 + (params.aware * mu ** 2 * lt_var))
            position = on_hand - backlog + pipeline  # what is on the shelf, plus on the way, minus what customers are waiting for
            gap = reorder_point - position
            place = gap > 0.5  # the position has fallen below the reorder point
            qty = np.where(place, np.ceil(gap + params.q * mu * review), 0.0)  # top up to the point, plus q weeks of demand as a batch
            arrive = k + lead[:, k]
            np.add.at(qty_buf, (idx, arrive), qty)
            np.add.at(ltq_buf, (idx, arrive), qty * lead[:, k])
            pipeline += qty
            order_qty[:, k] = qty
            n_orders += place

    order_total = n_orders * costs.order_cost
    total_demand = demand[start:].sum()
    return {
        "cost": hold + late + order_total, "holding": hold, "lateness": late, "ordering": order_total,
        "fill_rate": sold_now / total_demand if total_demand > 0 else np.ones(runs),
        "avg_shelf": shelf_days / days, "orders": n_orders, "order_qty": order_qty,
    }
