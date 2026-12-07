"""Tests for the ordering simulator and policies (V3). Demand and lead times here are made up for the tests."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from copilot.inventory import evaluate as ev
from copilot.inventory.leadtimes import build_pools
from copilot.inventory.sim import HISTORY_DAYS, Costs, PolicyParams, simulate

DAYS = 120
START = HISTORY_DAYS


def run(demand, ratio=1.0, z=1.0, q=0.0, aware=0.0, lead=7, price=2.0, costs=Costs(), runs=1):
    ratios = np.full((runs, len(demand) - START), ratio) if np.isscalar(ratio) else ratio
    return simulate(demand, START, price, lead, ratios, PolicyParams.make(np.full(runs, z), np.full(runs, q), np.full(runs, aware)), costs)


def steady(n=START + DAYS, per_day=5.0):
    return np.full(n, per_day)


def test_with_steady_demand_and_exact_lead_times_every_customer_is_served_on_the_day():
    out = run(steady(), z=1.0)
    assert out["fill_rate"][0] == pytest.approx(1.0) and out["lateness"][0] == 0


def test_cost_is_the_sum_of_its_three_parts():
    out = run(np.random.default_rng(0).poisson(5, START + DAYS).astype(float), ratio=1.5)
    assert out["cost"][0] == pytest.approx(out["holding"][0] + out["ordering"][0] + out["lateness"][0])


def test_no_demand_means_no_orders_no_lateness_and_everyone_served():
    out = run(np.zeros(START + DAYS))
    assert out["orders"][0] == 0 and out["ordering"][0] == 0 and out["lateness"][0] == 0 and out["fill_rate"][0] == 1.0


def test_a_bigger_safety_multiplier_holds_more_stock_and_is_never_later():
    demand = np.random.default_rng(1).poisson(5, START + DAYS).astype(float)
    ratios = np.clip(np.random.default_rng(2).normal(1, 0.5, (1, DAYS)), 0.3, 4)
    low, high = run(demand, ratios, z=0.0), run(demand, ratios, z=3.0)
    assert high["avg_shelf"][0] > low["avg_shelf"][0] and high["lateness"][0] <= low["lateness"][0]


def test_bigger_batches_mean_fewer_orders():
    demand = np.random.default_rng(1).poisson(5, START + DAYS).astype(float)
    assert run(demand, q=8.0)["orders"][0] < run(demand, q=0.0)["orders"][0]


def test_a_longer_delivery_than_planned_makes_customers_wait():
    demand = steady()
    on_time, slow = run(demand, ratio=1.0, z=0.0), run(demand, ratio=3.0, z=0.0)
    assert slow["lateness"][0] > on_time["lateness"][0] and slow["fill_rate"][0] < on_time["fill_rate"][0]


def test_an_order_placed_on_a_day_does_not_depend_on_demand_that_comes_later():
    base = np.random.default_rng(3).poisson(5, START + DAYS).astype(float)
    changed = base.copy()
    cut = START + 50
    changed[cut:] += 100  # wreck the future
    a, b = run(base, ratio=1.2)["order_qty"], run(changed, ratio=1.2)["order_qty"]
    assert (a[:, :50] == b[:, :50]).all()  # every order placed before the cut is identical
    assert (a != b).any()  # and the wrecking did change later ones, so the test could have failed


def test_the_same_lead_time_draws_give_the_same_answer_for_the_same_policy():
    demand = np.random.default_rng(4).poisson(5, START + DAYS).astype(float)
    ratios = np.random.default_rng(5).uniform(0.5, 2.0, (4, DAYS))
    assert (run(demand, ratios, runs=4)["cost"] == run(demand, ratios, runs=4)["cost"]).all()


def test_learning_the_lead_time_helps_when_the_nominal_lead_time_is_badly_wrong():
    demand = steady(START + 300)
    nominal, aware = run(demand, ratio=3.0, z=1.0, aware=0.0), run(demand, ratio=3.0, z=1.0, aware=1.0)
    assert aware["lateness"][0] < nominal["lateness"][0]


def test_textbook_numbers_follow_from_the_costs():
    z, q = ev.textbook_params(Costs(holding_rate_year=0.365, order_cost=50.0, backorder_rate_day=0.01), price=10.0, mu=4.0)
    h, b = 10.0 * 0.365 / 365, 10.0 * 0.01
    assert b / (b + h) == pytest.approx(0.909, abs=0.001) and z == pytest.approx(1.335, abs=0.01)  # the inverse normal of 0.909
    assert q * 4.0 * 7 == pytest.approx(np.sqrt(2 * 50.0 * 4.0 / h))


def deliveries_for_pools():
    rng = np.random.default_rng(0)
    rows = []
    for w in range(60):  # 60 weeks; weeks 40 to 43 slow (x2)
        for i in range(300):
            p = pd.Timestamp("2017-01-02") + pd.Timedelta(weeks=w, days=i % 5)
            days = float(rng.choice([8, 10, 10, 12])) * (2.0 if 40 <= w <= 43 else 1.0)
            rows.append(dict(purchase_ts=p, delivered_ts=p + pd.Timedelta(days=days), estimated_ts=p + pd.Timedelta(days=25), seller_state="SP", customer_state="MG",
                             n_sellers=1, total_days=days, transit_days=days - 1, late=False))
    return pd.DataFrame(rows)


def test_ratio_pools_keep_the_shape_of_slow_periods_apart_from_ordinary_ones():
    pools = build_pools(deliveries_for_pools())
    assert pools.slow.mean() > 1.7 * pools.normal.mean()
    assert 0.8 < pools.normal.mean() < 1.2
