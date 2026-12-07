"""The test protocol for the shared-budget comparison, fixed before any policy was scored.

items      the 300 sampled M5 series are split at random (seed 7) into 200 for learning and tuning and 100 that no policy ever sees.
portfolios 40 test portfolios of 10 items drawn from the 100 unseen items; test window = the last 182 days, which no policy tuned or trained on.
budget     beta x (money the formulas tie up on that portfolio when there is no limit); beta in {0.5, 0.7, 0.9}.
draws      16 random lead-time draws per portfolio and scene; every policy gets the same ones.
scenes     'normal', and 'disrupted' (orders placed in days 28 to 55 of the test take as long as in the real worst slow period).
tuning     the best formula settings are searched on 30 training portfolios in the training period, separately for each beta, with half
           the practice runs containing a four-week slowdown at a random time (the same practice the learning agent gets).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from copilot.inventory import evaluate as ev
from copilot.inventory.budget_env import BudgetEnv, EPISODE_DAYS, FORMULA, reference_commitment
from copilot.inventory.leadtimes import RatioPools
from copilot.inventory.portfolio import Heuristic, Portfolio, PortfolioSim, play
from copilot.inventory.sim import Costs

BETAS = (0.5, 0.7, 0.9)
N_TEST_PORTFOLIOS = 40
DRAWS = 16
TEST_START = ev.WINDOW - ev.TEST_DAYS
TUNE_PORTFOLIOS = 30
TUNE_DRAWS = 12
ZS_GRID = (0.3, 0.6, 1.0, 1.4)
QS_GRID = (0.4, 0.7, 1.0, 1.5)


def split_items(items: list) -> tuple[list, list]:
    perm = np.random.default_rng(7).permutation(len(items))
    return [items[i] for i in perm[:200]], [items[i] for i in perm[200:]]


def make_portfolio(items: list, rng: np.random.Generator, n: int = 10) -> Portfolio:
    pick = rng.choice(len(items), n, replace=False)
    return Portfolio([items[i].id for i in pick], np.array([items[i].price for i in pick]), np.array([items[i].base_lead for i in pick]), np.stack([items[i].demand for i in pick]))


@dataclass
class TestCase:
    port: Portfolio
    reference: float  # average money tied up by the formulas with no limit
    ratios: dict[str, np.ndarray]  # scene -> (DRAWS, N, EPISODE_DAYS)


def test_cases(test_items: list, pools: RatioPools, costs: Costs) -> list[TestCase]:
    cases = []
    for p in range(N_TEST_PORTFOLIOS):
        port = make_portfolio(test_items, np.random.default_rng(100 + p))
        normal = pools.sample(np.random.default_rng(5000 + 2 * p), "normal", (DRAWS, port.n, EPISODE_DAYS))
        disrupted = pools.sample(np.random.default_rng(5001 + 2 * p), "normal", (DRAWS, port.n, EPISODE_DAYS))
        a, b = ev.DISRUPTION_START, ev.DISRUPTION_START + ev.DISRUPTION_DAYS
        disrupted[:, :, a:b] = pools.sample(np.random.default_rng(9000 + p), "slow", (DRAWS, port.n, b - a))
        cases.append(TestCase(port, reference_commitment(port, TEST_START, EPISODE_DAYS, normal, costs), {"normal": normal, "disrupted": disrupted}))
    return cases


def score_heuristic(h: Heuristic, case: TestCase, scene: str, beta: float, costs: Costs) -> dict[str, float]:
    sim = PortfolioSim(case.port, TEST_START, EPISODE_DAYS, case.ratios[scene], beta * case.reference, costs)
    return {k: float(v.mean()) for k, v in play(sim, h).items()}


WIDE_ZS_GRID = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.2, 1.4, 1.7, 2.0)
WIDE_QS_GRID = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.85, 1.0, 1.25, 1.5, 2.0, 2.5)
WIDE_PORTFOLIOS = 120


def tune_heuristic(train_items: list, pools: RatioPools, costs: Costs, beta: float, seed: int = 0,
                   zs_grid: tuple = ZS_GRID, qs_grid: tuple = QS_GRID, n_portfolios: int = TUNE_PORTFOLIOS) -> tuple[Heuristic, list]:
    """Search the formula settings on practice portfolios; the winner is the one with the lowest cost relative to the untuned formulas.
    The defaults are the 64-setting search used for the main comparison; the follow-up passes finer grids and more practice portfolios."""
    rng = np.random.default_rng(seed + int(beta * 100))
    cases = []
    for _ in range(n_portfolios):
        port = make_portfolio(train_items, rng)
        start = int(rng.integers(28, 28 + 365 - EPISODE_DAYS + 1))
        ratios = pools.sample(rng, "normal", (TUNE_DRAWS, port.n, EPISODE_DAYS))
        half = TUNE_DRAWS // 2
        a = int(rng.integers(0, EPISODE_DAYS - ev.DISRUPTION_DAYS))
        ratios[:half, :, a:a + ev.DISRUPTION_DAYS] = pools.sample(rng, "slow", (half, port.n, ev.DISRUPTION_DAYS))
        ref = reference_commitment(port, start, EPISODE_DAYS, ratios, costs)
        cases.append((port, start, ratios, beta * ref))

    def cost(h: Heuristic, case) -> float:
        port, start, ratios, budget = case
        return float(play(PortfolioSim(port, start, EPISODE_DAYS, ratios, budget, costs), h)["cost"].mean())

    base = [cost(FORMULA, c) for c in cases]
    table = []
    for zs in zs_grid:
        for qs in qs_grid:
            for mode in ("proportional", "urgent"):
                for aware in (0, 1):
                    h = Heuristic(zs, qs, mode, aware)
                    rel = float(np.mean([cost(h, c) / b for c, b in zip(cases, base)]))
                    table.append((rel, h))
    table.sort(key=lambda x: x[0])
    return table[0][1], [(round(r, 4), h) for r, h in table[:5]]


def score_agent(model, case: TestCase, scene: str, beta: float, costs: Costs, pools: RatioPools, bases: dict | None = None) -> dict[str, float]:
    """Play one portfolio with a trained agent: one environment per lead-time draw, stepped together so the agent decides in batches."""
    envs = [BudgetEnv([], pools, costs, bases=bases) for _ in range(DRAWS)]
    obs = []
    for r, env in enumerate(envs):
        o, _ = env.reset(options=dict(portfolio=case.port, start=TEST_START, ratios=case.ratios[scene][r:r + 1], budget=beta * case.reference, beta=beta))
        obs.append(o)
    done = [False] * DRAWS
    while not all(done):
        live = [i for i in range(DRAWS) if not done[i]]
        actions, _ = model.predict(np.stack([obs[i] for i in live]), deterministic=True)
        for i, a in zip(live, actions):
            o, _, d, _, _ = envs[i].step(a)
            obs[i], done[i] = o, d
    results = [env.sim.result() for env in envs]
    return {k: float(np.mean([r[k][0] for r in results])) for k in results[0]}
