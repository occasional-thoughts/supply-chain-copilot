"""Many items sharing one budget: the problem a per-item formula cannot solve.

Every item is simulated as in `sim.py`, but now the company can only have so much money tied up in stock at once: the value of what
is on the shelf plus what is on order may not exceed a BUDGET. When the policies of all the items together want more than that, someone
has to decide who gets stock and who waits. That decision is what is compared here.

Timeline of one week (review at the start of day k, k a multiple of 7):
  1. the policy looks at the shelf, the orders on the way and the demand history up to YESTERDAY, and says what to order;
  2. orders are cut down to fit the budget (how is a policy's choice: see `fit_budget`);
  3. seven days pass: parcels arrive, customers are served or kept waiting, costs are charged.

Everything is vectorised over `runs` (random lead-time draws) so that heuristics can be scored on many draws at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import NormalDist

import numpy as np

from copilot.inventory.sim import HISTORY_DAYS, LT_ALPHA, REVIEW_DAYS, Costs

def z_critical(costs: Costs) -> float:
    """Safety multiplier from the cost trade-off. The ratio is the same for every item because both costs scale with price."""
    h = costs.holding_rate_year / 365.0
    b = costs.backorder_rate_day
    return NormalDist().inv_cdf(min(0.999, max(0.5, b / (b + h))))


def eoq_units(costs: Costs, price: np.ndarray, mu: np.ndarray) -> np.ndarray:
    h = price * costs.holding_rate_year / 365.0
    return np.sqrt(2 * costs.order_cost * np.maximum(mu, 0.05) / h)


@dataclass
class Portfolio:
    ids: list[str]
    price: np.ndarray  # (N,)
    base_lead: np.ndarray  # (N,) days
    demand: np.ndarray  # (N, T) daily units, history first

    @property
    def n(self) -> int:
        return len(self.ids)


class PortfolioSim:
    def __init__(self, port: Portfolio, start: int, days: int, ratios: np.ndarray, budget: np.ndarray | float, costs: Costs = Costs(), review: int = REVIEW_DAYS):
        runs, n, d = ratios.shape
        assert n == port.n and d == days and start >= HISTORY_DAYS and start + days <= port.demand.shape[1]
        self.port, self.start, self.days, self.costs, self.review = port, start, days, costs, review
        self.runs, self.n = runs, n
        self.budget = np.broadcast_to(np.asarray(budget, dtype=float), (runs,)).copy()
        self.h_day = port.price * costs.holding_rate_year / 365.0  # (N,)
        self.b_day = port.price * costs.backorder_rate_day
        self.lead = np.maximum(1, np.rint(port.base_lead[None, :, None] * ratios)).astype(np.int64)
        horizon = days + int(self.lead.max()) + 2
        self.qty_buf = np.zeros((runs, n, horizon))
        self.ltq_buf = np.zeros((runs, n, horizon))
        mu0 = port.demand[:, start - HISTORY_DAYS:start].mean(axis=1)
        self.on_hand = np.broadcast_to(np.ceil(mu0 * (port.base_lead + review)), (runs, n)).copy()
        self.backlog = np.zeros((runs, n))
        self.pipeline = np.zeros((runs, n))
        self.lt_est = np.broadcast_to(port.base_lead.astype(float), (runs, n)).copy()
        self.lt_var = np.zeros((runs, n))
        self.k = 0
        self.hold = np.zeros(runs); self.late = np.zeros(runs); self.ordering = np.zeros(runs)
        self.sold_now = np.zeros(runs); self.committed_sum = np.zeros(runs); self.orders = np.zeros(runs)
        self.violations = 0
        self._idx_r = np.arange(runs)[:, None]; self._idx_n = np.arange(n)[None, :]
        self._since = 0.0  # cost accrued since the last call to run_week

    # ---- what a policy may look at (nothing from today or later) ------------------------------------------------------
    def stats(self) -> tuple[np.ndarray, np.ndarray]:
        t = self.start + self.k
        w = self.port.demand[:, t - HISTORY_DAYS:t]
        return w.mean(axis=1), w.std(axis=1, ddof=1)

    def position(self) -> np.ndarray:
        return self.on_hand - self.backlog + self.pipeline

    def committed(self) -> np.ndarray:
        return ((self.on_hand + self.pipeline) * self.port.price).sum(axis=1)

    @property
    def finished(self) -> bool:
        return self.k >= self.days

    # ---- ordering -----------------------------------------------------------------------------------------------------
    def place(self, qty: np.ndarray) -> None:
        """Place orders now. Anything beyond the budget is cut back proportionally and counted as a violation (a policy should have fitted it)."""
        qty = np.floor(np.maximum(qty, 0.0) + 1e-9)
        value = (qty * self.port.price).sum(axis=1)
        room = np.maximum(self.budget - self.committed(), 0.0)
        over = value > room + 1e-6
        if over.any():
            self.violations += int(over.sum())
            scale = np.where(over, room / np.where(value > 0, value, 1.0), 1.0)
            qty = np.floor(qty * scale[:, None])
        placed = qty > 0
        arrive = self.k + self.lead[:, :, min(self.k, self.days - 1)]
        np.add.at(self.qty_buf, (self._idx_r, self._idx_n, arrive), qty)
        np.add.at(self.ltq_buf, (self._idx_r, self._idx_n, arrive), qty * self.lead[:, :, min(self.k, self.days - 1)])
        self.pipeline += qty
        self.orders += placed.sum(axis=1)
        cost = placed.sum(axis=1) * self.costs.order_cost
        self.ordering += cost
        self._since += cost

    # ---- time ---------------------------------------------------------------------------------------------------------
    def run_week(self) -> np.ndarray:
        """Advance up to `review` days. Returns each run's cost since the previous call (ordering at the last review included)."""
        before = self._since
        acc = np.zeros(self.runs) + before
        self._since = 0.0
        for _ in range(min(self.review, self.days - self.k)):
            k, t = self.k, self.start + self.k
            self.committed_sum += self.committed()
            arrived = self.qty_buf[:, :, k]
            got = arrived > 0
            if got.any():
                obs = np.where(got, self.ltq_buf[:, :, k] / np.where(got, arrived, 1.0), 0.0)
                self.lt_var = np.where(got, (1 - LT_ALPHA) * (self.lt_var + LT_ALPHA * (obs - self.lt_est) ** 2), self.lt_var)
                self.lt_est = np.where(got, (1 - LT_ALPHA) * self.lt_est + LT_ALPHA * obs, self.lt_est)
            self.on_hand = self.on_hand + arrived
            self.pipeline = self.pipeline - arrived
            clear = np.minimum(self.on_hand, self.backlog)
            self.on_hand -= clear; self.backlog -= clear
            d = self.port.demand[:, t][None, :]
            sold = np.minimum(self.on_hand, d)
            self.on_hand -= sold; self.backlog += d - sold
            self.sold_now += sold.sum(axis=1)
            h = (self.on_hand * self.h_day).sum(axis=1)
            l = (self.backlog * self.b_day).sum(axis=1)
            self.hold += h; self.late += l
            acc += h + l
            self.k += 1
        return acc

    def result(self) -> dict[str, np.ndarray]:
        demand = self.port.demand[:, self.start:self.start + self.days].sum()
        return {
            "cost": self.hold + self.late + self.ordering, "holding": self.hold, "lateness": self.late, "ordering": self.ordering,
            "fill_rate": self.sold_now / demand, "avg_committed": self.committed_sum / self.days, "orders": self.orders,
            "violations": np.full(self.runs, float(self.violations)),
        }


# ---- policies built from formulas --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Heuristic:
    """Formula orders, cut to the budget. zs and qs scale the textbook buffer and batch size; mode says who gets the money when
    there is not enough ('proportional': everyone gets the same share of what they want; 'urgent': least days of cover first);
    aware: plan with the lead times actually observed."""
    zs: float = 1.0
    qs: float = 1.0
    mode: str = "urgent"
    aware: int = 0


def wanted_orders(sim: PortfolioSim, h: Heuristic) -> np.ndarray:
    """What the formulas would order for every item and run, ignoring the budget."""
    mu, sd = sim.stats()
    base = sim.port.base_lead.astype(float)
    l_hat = sim.lt_est if h.aware else np.broadcast_to(base, sim.lt_est.shape)
    cover = l_hat + sim.review
    var_l = sim.lt_var if h.aware else 0.0
    reorder = mu * cover + h.zs * z_critical(sim.costs) * np.sqrt(cover * sd ** 2 + mu ** 2 * var_l)
    batch = h.qs * eoq_units(sim.costs, sim.port.price, mu)
    gap = reorder - sim.position()
    return np.where(gap > 0.5, np.ceil(gap + batch), 0.0)


def cover_days(sim: PortfolioSim) -> np.ndarray:
    mu, _ = sim.stats()
    return sim.position() / np.maximum(mu, 0.05)


def fit_budget(sim: PortfolioSim, want: np.ndarray, mode: str) -> np.ndarray:
    """Cut `want` so the money committed stays within the budget."""
    price = sim.port.price
    room = np.maximum(sim.budget - sim.committed(), 0.0)
    value = want * price
    total = value.sum(axis=1)
    fits = total <= room + 1e-9
    if fits.all():
        return want
    if mode == "proportional":
        scale = np.where(fits, 1.0, room / np.where(total > 0, total, 1.0))
        return np.floor(want * scale[:, None])
    order = np.argsort(cover_days(sim), axis=1, kind="stable")  # most urgent first
    result = np.zeros_like(want)
    left = room.copy()
    for j in range(want.shape[1]):  # each item in turn takes what it wants, or what is left of the money
        col = order[:, j]
        rows = np.arange(want.shape[0])
        qty = np.minimum(want[rows, col], np.floor(left / price[col]))
        result[rows, col] = qty
        left = left - qty * price[col]
    return result


def play(sim: PortfolioSim, h: Heuristic) -> dict[str, np.ndarray]:
    while not sim.finished:
        sim.place(fit_budget(sim, wanted_orders(sim, h), h.mode))
        sim.run_week()
    return sim.result()
