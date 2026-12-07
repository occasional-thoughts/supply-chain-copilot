"""Tests for the shared-budget simulator and the learning game (V3 phase 2). Items and demand are made up for the tests."""

from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from copilot.inventory.budget_env import BudgetEnv, FORMULA, factor_from_action, reference_commitment
from copilot.inventory.leadtimes import RatioPools
from copilot.inventory.portfolio import Heuristic, Portfolio, PortfolioSim, fit_budget, play, wanted_orders
from copilot.inventory.sim import HISTORY_DAYS, Costs

DAYS = 98
START = HISTORY_DAYS
N = 5


def portfolio(seed=0, n=N):
    rng = np.random.default_rng(seed)
    return Portfolio([f"I{i}" for i in range(n)], rng.uniform(1, 9, n), rng.choice([7, 14, 21], n), rng.poisson(rng.uniform(2, 9, (n, 1)), (n, START + DAYS)).astype(float))


def ratios(runs=3, n=N, seed=1, spread=0.4):
    return np.clip(np.random.default_rng(seed).normal(1, spread, (runs, n, DAYS)), 0.4, 4)


def sim(port=None, budget=np.inf, runs=3, seed=1):
    port = port or portfolio()
    return PortfolioSim(port, START, DAYS, ratios(runs, port.n, seed), budget, Costs())


def test_money_tied_up_never_passes_the_budget_for_any_sharing_rule():
    port = portfolio()
    unlimited = play(sim(port), FORMULA)["avg_committed"].mean()
    for mode in ("proportional", "urgent"):
        s = sim(port, budget=0.5 * unlimited)
        h = Heuristic(1.0, 1.0, mode)
        while not s.finished:
            s.place(fit_budget(s, wanted_orders(s, h), mode))
            assert (s.committed() <= s.budget + 1e-6).all()
            s.run_week()
        assert s.violations == 0


def test_a_tighter_budget_means_less_money_tied_up_and_more_waiting_customers():
    port = portfolio()
    loose = play(sim(port), FORMULA)
    tight = play(sim(port, budget=0.4 * loose["avg_committed"].mean()), FORMULA)
    assert tight["avg_committed"].mean() < loose["avg_committed"].mean()
    assert tight["lateness"].mean() > loose["lateness"].mean()


def test_most_urgent_first_serves_the_item_with_the_least_cover_before_the_others():
    s = sim()
    want = np.full((3, N), 10.0)
    s.on_hand[:] = [50.0, 1.0, 50.0, 50.0, 50.0]  # item 1 is nearly out
    s.budget[:] = s.committed() + 10 * s.port.price[1] + 0.5  # room for exactly item 1's order and nothing else
    out = fit_budget(s, want, "urgent")
    assert (out[:, 1] == 10).all() and (out[:, [0, 2, 3, 4]].sum() == 0)


def test_sharing_equally_gives_every_item_the_same_share_of_what_it_wanted():
    s = sim()
    want = np.full((3, N), 10.0)
    s.budget[:] = s.committed() + 0.5 * (want * s.port.price).sum(axis=1)
    out = fit_budget(s, want, "proportional")
    assert ((out >= 4) & (out <= 5)).all()


def test_the_history_a_policy_sees_never_includes_today():
    port = portfolio()
    s = sim(port)
    before = s.stats()
    port.demand[:, START] = 10_000  # today's demand (day 0 of the run) is not yet known at the first review
    assert all((a == b).all() for a, b in zip(before, s.stats()))


def test_the_same_inputs_give_the_same_cost():
    port = portfolio()
    a, b = play(sim(port), FORMULA)["cost"], play(sim(port), FORMULA)["cost"]
    assert (a == b).all()


def test_cost_is_the_sum_of_its_parts():
    out = play(sim(budget=300.0), FORMULA)
    assert out["cost"] == pytest.approx(out["holding"] + out["ordering"] + out["lateness"])


# ---- the game ----------------------------------------------------------------------------------------------------------


class _Item:
    def __init__(self, i, port):
        self.id, self.price, self.base_lead, self.demand = port.ids[i], port.price[i], int(port.base_lead[i]), port.demand[i]


def episode_inputs(seed=0):
    port = portfolio(seed)
    r = ratios(1, port.n, seed)
    ref = reference_commitment(port, START, DAYS, np.repeat(r, 8, axis=0), Costs())
    return port, r, 0.6 * ref


def run_env(action, seed=0):
    port, r, budget = episode_inputs(seed)
    pools = RatioPools(np.array([1.0]), np.array([2.0]), ("a", "b"), {})
    env = BudgetEnv([], pools, Costs())
    obs, _ = env.reset(options=dict(portfolio=port, start=START, ratios=r, budget=budget))
    total, done, steps = 0.0, False, 0
    while not done:
        obs, rew, done, _, _ = env.step(np.array([action], dtype=np.float32))
        total += rew; steps += 1
        assert np.isfinite(obs).all() and obs.shape == env.observation_space.shape
    return env, total, steps, (port, r, budget)


def test_answering_zero_every_time_is_exactly_the_formulas_with_most_urgent_first():
    env, _, _, (port, r, budget) = run_env(0.0)
    twin = PortfolioSim(port, START, DAYS, r, budget, Costs())
    assert env.total_cost == pytest.approx(float(play(twin, FORMULA)["cost"][0]))


def test_the_reward_adds_up_to_minus_the_total_cost_over_the_scale():
    env, total, _, _ = run_env(0.3)
    assert total == pytest.approx(-env.total_cost / env.scale)


def test_the_action_really_changes_what_happens_and_more_is_not_always_better():
    # Under a binding money limit, ordering 3x the formula's quantity ties money up in the wrong items, so fewer customers are
    # served; a third of it orders more often (higher ordering cost) but serves more. Found by running it, so the test pins
    # that the three answers differ, not a direction I assumed in advance.
    fills = [run_env(a)[0].sim.result()["fill_rate"][0] for a in (-1.0, 0.0, 1.0)]
    assert len(set(round(float(f), 4) for f in fills)) == 3


def test_the_agent_can_never_push_the_money_tied_up_past_the_budget():
    for a in (-0.2, 0.5, 1.0):
        env, _, _, _ = run_env(a)
        assert env.sim.result()["violations"][0] == 0


def test_action_to_factor_mapping_has_the_documented_anchor_points():
    assert factor_from_action(0.0) == 1.0 and factor_from_action(-1.0) == pytest.approx(1 / 3) and factor_from_action(1.0) == 3.0


@pytest.mark.parametrize("mode", ["urgent", "proportional"])
def test_answering_zero_with_a_tuned_base_is_exactly_that_tuned_formula(mode):
    tuned = Heuristic(0.4, 0.6, mode, 0)
    port, r, budget = episode_inputs(2)
    pools = RatioPools(np.array([1.0]), np.array([2.0]), ("a", "b"), {})
    env = BudgetEnv([], pools, Costs(), bases={0.5: tuned, 0.9: Heuristic(1.0, 1.0, "urgent", 0)})
    env.reset(options=dict(portfolio=port, start=START, ratios=r, budget=budget, beta=0.5))
    done = False
    while not done:
        _, _, done, _, _ = env.step(np.array([0.0], dtype=np.float32))
    twin = PortfolioSim(port, START, DAYS, r, budget, Costs())
    assert env.total_cost == pytest.approx(float(play(twin, tuned)["cost"][0]))
    assert env.sim.result()["violations"][0] == 0


def test_the_nearest_budget_share_picks_the_tuned_base():
    a, b = Heuristic(0.3, 0.4, "urgent", 0), Heuristic(0.6, 0.7, "proportional", 0)
    port, r, budget = episode_inputs(3)
    pools = RatioPools(np.array([1.0]), np.array([2.0]), ("a", "b"), {})
    env = BudgetEnv([], pools, Costs(), bases={0.5: a, 0.9: b})
    env.reset(options=dict(portfolio=port, start=START, ratios=r, budget=budget, beta=0.55))
    assert env.base == a
    env.reset(options=dict(portfolio=port, start=START, ratios=r, budget=budget, beta=0.85))
    assert env.base == b


def test_a_wider_search_grid_can_only_find_a_practice_cost_as_good_or_better():
    from copilot.inventory import protocol as pr
    big = Portfolio([f"I{i}" for i in range(12)], np.linspace(1, 9, 12), np.tile([7, 14, 21], 4),
                    np.random.default_rng(9).poisson(np.linspace(2, 9, 12)[:, None], (12, 430)).astype(float))
    items = [_Item(i, big) for i in range(12)]
    pools = RatioPools(np.array([0.8, 1.0, 1.4]), np.array([1.5, 2.0, 3.0]), ("a", "b"), {})
    small, top_small = pr.tune_heuristic(items, pools, Costs(), 0.7, zs_grid=(0.3, 1.0), qs_grid=(0.4, 1.0), n_portfolios=3)
    wide, top_wide = pr.tune_heuristic(items, pools, Costs(), 0.7, zs_grid=(0.3, 0.6, 1.0), qs_grid=(0.4, 0.7, 1.0), n_portfolios=3)
    assert top_wide[0][0] <= top_small[0][0] + 1e-12


def test_the_sensitivity_report_renders_from_scores_and_shows_a_cut_in_served_demand():
    from copilot.inventory import protocol as pr
    from copilot.inventory.report_sensitivity import FROZEN, RETUNED, SHARED, URGENT, render

    def rows(cost, fill):
        return [{"cost": cost * (1 + 0.01 * i), "fill_rate": fill, "avg_committed": 1.0, "reference": 2.0} for i in range(6)]

    def block(cost, fill):
        return {str(b): {"normal": rows(cost, fill), "disrupted": rows(cost, fill)} for b in pr.BETAS}

    scores = {"base": {RETUNED: block(100, 0.80), SHARED: block(120, 0.84), URGENT: block(130, 0.82), FROZEN: block(100, 0.80), "ppo-seed1": block(101, 0.8), "ppo-seed2": block(102, 0.8)}}
    tuned = {"base": {str(b): {"zs": 0.3, "qs": 0.4, "mode": "urgent", "aware": 0, "rel": 0.8} for b in pr.BETAS}}
    text = render(scores, tuned, [("base", {})], ["ppo-seed1", "ppo-seed2"], ["READING"])
    assert "+20.0%" in text and "-4.0" in text and "READING" in text  # the simple rule costs 20% more; the retuned formulas serve 4 points fewer
