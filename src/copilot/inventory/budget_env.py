"""The shared-budget ordering problem as a game for a learning agent (Gymnasium).

One decision at a time: each week, the items for which the textbook formulas want to order are lined up from most to least urgent
(fewest days of cover first). The agent sees one item and the state of the whole warehouse, and answers with a number: how much of the
formula's quantity to actually order (1 = as the formula says, from a third of it to three times it). Orders can never push the money tied up
past the budget. When every item of the week has been decided, a week passes and the agent is charged what that week cost: holding,
orders placed, and customers kept waiting.

The agent is a ADJUSTER of the formulas, not a replacement: doing nothing special (answer 1.0 every time) gives the formula policy with
'most urgent first' budget allocation. Anything better than that has to be learned.
"""

from __future__ import annotations

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from copilot.inventory.leadtimes import RatioPools
from copilot.inventory.portfolio import Heuristic, Portfolio, PortfolioSim, cover_days, fit_budget, play, wanted_orders
from copilot.inventory.sim import Costs

N_FEATURES = 17
MAX_FACTOR = 3.0
EPISODE_DAYS = 182
DISRUPTION_DAYS = 28
BETA_RANGE = (0.4, 1.0)  # budget as a share of what the formulas would tie up with no limit
FORMULA = Heuristic(1.0, 1.0, "urgent", 0)  # what "answer 1.0 every time" means


def factor_from_action(a: float) -> float:
    """3 ** a: 1/3 of the formula's quantity at a = -1, exactly the formula at 0, 3 times it at +1.
    Smooth and never zero. (The first version let a <= -0.67 mean 'order nothing'; that flat region trapped every training run in a
    do-nothing habit, see docs/inventory-budget.md.)"""
    return float(np.clip(MAX_FACTOR ** float(np.clip(a, -1.0, 1.0)), 0.0, MAX_FACTOR))


def reference_commitment(port: Portfolio, start: int, days: int, ratios: np.ndarray, costs: Costs) -> float:
    """Average money tied up by the formulas when there is no budget: the yardstick the budget is a share of."""
    sim = PortfolioSim(port, start, days, ratios[:8], np.inf, costs)
    return float(play(sim, FORMULA)["avg_committed"].mean())


class BudgetEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, items: list, pools: RatioPools, costs: Costs = Costs(), n_items: int = 10, train_first: int = 28, train_days: int = 365, seed: int = 0,
                 bases: dict[float, Heuristic] | None = None, train_betas: tuple[float, ...] | None = None):
        """bases: budget share -> tuned formula. When given, 'answer 1.0 every time' is the tuned formula for the nearest budget share
        (the agent adjusts THAT) instead of the untuned FORMULA. train_betas: practise only at these budget shares (+-0.05)."""
        super().__init__()
        self.bases, self.train_betas = bases, train_betas
        self.base = FORMULA
        self.items, self.pools, self.costs, self.n_items = items, pools, costs, n_items
        self.train_first, self.train_days = train_first, train_days
        self.rng = np.random.default_rng(seed)
        self.observation_space = spaces.Box(-10.0, 10.0, shape=(N_FEATURES,), dtype=np.float32)
        self.action_space = spaces.Box(-1.0, 1.0, shape=(1,), dtype=np.float32)
        self.sim: PortfolioSim | None = None

    # ---- starting an episode --------------------------------------------------------------------------------------------
    def reset(self, *, seed=None, options=None):
        if seed is not None:
            self.rng = np.random.default_rng(seed)
        options = options or {}
        if "portfolio" in options:  # a fixed episode, used when scoring
            port, start, ratios, budget = options["portfolio"], options["start"], options["ratios"], options["budget"]
        else:  # a random one, used when learning
            pick = self.rng.choice(len(self.items), self.n_items, replace=False)
            port = Portfolio([self.items[i].id for i in pick], np.array([self.items[i].price for i in pick]),
                             np.array([self.items[i].base_lead for i in pick]), np.stack([self.items[i].demand for i in pick]))
            start = int(self.rng.integers(self.train_first, self.train_first + self.train_days - EPISODE_DAYS + 1))
            ratios = self.pools.sample(self.rng, "normal", (1, port.n, EPISODE_DAYS))
            if self.rng.random() < 0.5:  # half of the practice runs contain a four-week slowdown at a random time
                a = int(self.rng.integers(0, EPISODE_DAYS - DISRUPTION_DAYS))
                ratios[:, :, a:a + DISRUPTION_DAYS] = self.pools.sample(self.rng, "slow", (1, port.n, DISRUPTION_DAYS))
            ref = reference_commitment(port, start, EPISODE_DAYS, np.repeat(ratios, 8, axis=0), self.costs)
            if self.train_betas:
                beta = float(self.rng.choice(self.train_betas)) + float(self.rng.uniform(-0.05, 0.05))
            else:
                beta = float(self.rng.uniform(*BETA_RANGE))
            budget = beta * ref
            options = {**options, "beta": beta}
        if self.bases:  # the tuned formula of the nearest budget share is what 'answer 1.0' means this episode
            beta = options.get("beta", 0.7)
            self.base = self.bases[min(self.bases, key=lambda b: abs(b - beta))]
        self.port, self.budget_value = port, float(budget)
        self.sim = PortfolioSim(port, start, ratios.shape[-1], ratios, budget, self.costs)
        self.weekly_value = float((port.demand[:, start - 28:start].mean(axis=1) * 7 * port.price).sum())
        self.scale = max(0.1 * self.weekly_value, 1e-6)
        self.total_cost = 0.0
        self.pending = 0.0
        self._start_week()
        return self._obs(), {}

    def _start_week(self) -> None:
        """Find the items to decide this week; if there are none, let weeks pass until there are (or the year ends)."""
        sim = self.sim
        while True:
            if sim.finished:
                self.queue, self.want, self.ptr = [], np.zeros(self.port.n), 0
                return
            if self.bases:
                want = fit_budget(sim, wanted_orders(sim, self.base), self.base.mode)[0]  # what the tuned formula would order, after its budget rule
            else:
                want = wanted_orders(sim, FORMULA)[0]
            order = np.argsort(cover_days(sim)[0], kind="stable")
            self.queue = [int(i) for i in order if want[i] > 0]
            self.want = want
            self.ptr = 0
            if self.queue:
                return
            cost = float(sim.run_week()[0])  # nothing to decide this week: it still has to be paid for
            self.total_cost += cost
            self.pending -= cost / self.scale

    # ---- what the agent sees ------------------------------------------------------------------------------------------
    def _obs(self) -> np.ndarray:
        sim, port = self.sim, self.port
        if sim.finished or self.ptr >= len(self.queue):
            return np.zeros(N_FEATURES, dtype=np.float32)
        i = self.queue[self.ptr]
        mu, _ = sim.stats()
        mu_i = max(float(mu[i]), 0.05)
        room = max(self.budget_value - float(sim.committed()[0]), 0.0)
        lt_ratio = sim.lt_est[0] / port.base_lead - 1.0
        want_value = self.want[i] * port.price[i]
        f = [
            sim.position()[0, i] / mu_i / (port.base_lead[i] + 7),
            self.want[i] / (mu_i * 7),
            sim.backlog[0, i] / mu_i / 7,
            lt_ratio[i],
            np.sqrt(sim.lt_var[0, i]) / port.base_lead[i],
            port.base_lead[i] / 42.0,
            np.log(port.price[i]) / 3.0,
            mu_i * 7 * port.price[i] / max(self.budget_value, 1e-6) * 10,
            want_value / max(room, 1e-6),
            room / max(self.budget_value, 1e-6),
            float(sim.committed()[0]) / max(self.budget_value, 1e-6),
            float(lt_ratio.mean()),
            float((sim.backlog[0] > 0).mean()),
            (len(self.queue) - self.ptr) / self.port.n,
            sim.k / sim.days,
            self.budget_value / max(self.weekly_value, 1e-6) / 10,
            float(np.sqrt(sim.lt_var[0]).mean() / port.base_lead.mean()),
        ]
        return np.clip(np.asarray(f, dtype=np.float32), -10.0, 10.0)

    # ---- one decision ------------------------------------------------------------------------------------------------------
    def step(self, action):
        sim, port = self.sim, self.port
        if not self.queue:  # the year was over before any decision was needed
            return self._obs(), self.pending, True, False, {}
        i = self.queue[self.ptr]
        qty = np.floor(factor_from_action(float(np.asarray(action).reshape(-1)[0])) * self.want[i])
        room = max(self.budget_value - float(sim.committed()[0]), 0.0)
        qty = min(qty, np.floor(room / port.price[i]))
        order = np.zeros((1, port.n))
        order[0, i] = max(qty, 0.0)
        sim.place(order)
        self.ptr += 1
        reward = 0.0
        if self.ptr >= len(self.queue):
            cost = float(sim.run_week()[0])
            self.total_cost += cost
            reward = -cost / self.scale
            self._start_week()
        reward += self.pending
        self.pending = 0.0
        return self._obs(), reward, bool(sim.finished and not self.queue), False, {}
