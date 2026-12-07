"""The stock advisor: what to order when money for stock is limited and deliveries may slow down. Used by the assistant as a tool.

It runs the cost simulator (`portfolio.py`) on one fixed sample portfolio of 10 products (real M5 sales, delivery risk shaped by
real Olist deliveries) and compares two ways of ordering:

* the SIMPLE rule: each product's textbook order formula, and when the money runs short everybody gets the same share of what it wants;
* the RECOMMENDED policy: the same formulas with the buffer, batch size and sharing rule tuned for that money limit on practice
  portfolios (the 'tuned formulas' of docs/inventory-budget.md). The learning agent is NOT used: it did not beat these.

It is advice from a simulation with assumed cost rates, on a sample of 10 products. It is not connected to the 40-product network the
port-closure tools work on. It changes nothing; a human decides.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from copilot.inventory.budget_env import EPISODE_DAYS, FORMULA, reference_commitment
from copilot.inventory.leadtimes import RatioPools
from copilot.inventory.portfolio import Heuristic, Portfolio, PortfolioSim, play
from copilot.inventory.sim import Costs

SIMPLE = Heuristic(1.0, 1.0, "proportional", 0)  # textbook formulas, money shared equally when short
LIMITS = (30, 100)  # money limit, percent of what the formulas would normally tie up
MAX_EXTRA_DAYS = 42
SAMPLE_NOTE = (
    "Advice from a simulation of 10 sample products (real sales from the M5 data, delivery delays shaped like real Olist deliveries) "
    "with assumed cost rates in made-up units. It is not your own product data and is not connected to the port scenarios."
)

_SHARING = {
    "proportional": "when money runs short every product gets the same share of what it wants",
    "urgent": "when money runs short the products with the least stock left are served first",
}


def _units(value: float) -> int:
    return int(np.floor(value + 0.5))


@dataclass
class StockAdvisor:
    port: Portfolio
    reference: float                    # average money the formulas tie up with no limit on this portfolio
    pools: RatioPools
    tuned: dict[float, Heuristic]       # money limit share (0.5, 0.7, 0.9) -> tuned formula settings
    costs: Costs = Costs()
    draws: int = 16
    seed: int = 4242
    start: int = 0                      # day of the data where the simulated year begins

    # ---- building it from the data folder (returns None when the data is not there) ------------------------------------
    @classmethod
    def from_data(cls, directory: Path | None = None) -> "StockAdvisor | None":
        import pandas as pd

        from copilot.inventory import evaluate as ev
        from copilot.inventory import protocol as pr
        from copilot.inventory.leadtimes import build_pools
        from copilot.realdata.paths import data_dir, olist_parquet

        root = directory or data_dir()
        deliveries = (directory / "olist-parquet" if directory else olist_parquet()) / "deliveries.parquet"
        tuned_file = root / "inventory-budget" / "tuned.json"
        if not (root / "m5-clean").exists() or not deliveries.exists() or not tuned_file.exists():
            return None
        pools = build_pools(pd.read_parquet(deliveries))
        _, test_items = pr.split_items(ev.load_items(root / "m5-clean", 300))
        port = pr.make_portfolio(test_items, np.random.default_rng(100))  # the first test portfolio, a fixed sample
        costs = Costs()
        normal = pools.sample(np.random.default_rng(5000), "normal", (pr.DRAWS, port.n, EPISODE_DAYS))
        tuned = {float(b): Heuristic(t["zs"], t["qs"], t["mode"], t["aware"]) for b, t in json.loads(tuned_file.read_text()).items()}
        return cls(port, reference_commitment(port, pr.TEST_START, EPISODE_DAYS, normal, costs), pools, tuned, costs, start=pr.TEST_START)

    # ---- the advice --------------------------------------------------------------------------------------------------
    def _nearest(self, beta: float) -> tuple[float, Heuristic]:
        key = min(self.tuned, key=lambda b: abs(b - beta))
        return key, self.tuned[key]

    def _play(self, h: Heuristic, beta: float, ratios: np.ndarray) -> dict[str, float]:
        sim = PortfolioSim(self.port, self.start, EPISODE_DAYS, ratios, beta * self.reference, self.costs)
        r = play(sim, h)
        cost = r["cost"]
        return {
            "total_cost": _units(cost.mean()),
            "bad_case_total_cost": _units(np.percentile(cost, 90)),
            "holding_cost": _units(r["holding"].mean()),
            "ordering_cost": _units(r["ordering"].mean()),
            "lateness_cost": _units(r["lateness"].mean()),
            "demand_served_on_the_day_percent": round(100 * float(r["fill_rate"].mean()), 1),
            "money_tied_up_percent_of_limit": round(100 * float(r["avg_committed"].mean()) / (beta * self.reference), 1),
            "orders_placed": _units(r["orders"].mean()),
        }

    def advise(self, limit_percent: int, extra_delivery_days: int = 0, slowdown_length_days: int = 0, start_in_days: int = 0) -> dict:
        lo, hi = LIMITS
        if not lo <= limit_percent <= hi:
            raise ValueError(f"money_limit_percent must be between {lo} and {hi}")
        if extra_delivery_days:
            if not 1 <= extra_delivery_days <= MAX_EXTRA_DAYS:
                raise ValueError(f"extra_delivery_days must be between 1 and {MAX_EXTRA_DAYS}")
            if slowdown_length_days < 1 or start_in_days < 0 or start_in_days + slowdown_length_days > EPISODE_DAYS:
                raise ValueError(f"the slowdown must fit inside the {EPISODE_DAYS} simulated days: start_in_days + slowdown_length_days <= {EPISODE_DAYS}")
        beta = limit_percent / 100
        ratios = self.pools.sample(np.random.default_rng(self.seed), "normal", (self.draws, self.port.n, EPISODE_DAYS))
        if extra_delivery_days:
            a, b = start_in_days, start_in_days + slowdown_length_days
            ratios[:, :, a:b] += extra_delivery_days / self.port.base_lead[None, :, None]  # orders placed in the window arrive that many days later
        tuned_for, h = self._nearest(beta)
        recommended = self._play(h, beta, ratios)
        simple = self._play(SIMPLE, beta, ratios)
        saving = round(100 * (simple["total_cost"] - recommended["total_cost"]) / max(simple["total_cost"], 1), 1)
        slow = f"; deliveries {extra_delivery_days} days slower for {slowdown_length_days} days starting in {start_in_days} days" if extra_delivery_days else ""
        limit_money = _units(beta * self.reference)

        def move(name: str, label: str, lower: str = "lower", higher: str = "higher") -> str:
            d = recommended[name] - simple[name]
            return f"{label} {abs(d)} {lower if d < 0 else higher}" if d else f"{label} the same"

        served = round(recommended["demand_served_on_the_day_percent"] - simple["demand_served_on_the_day_percent"], 1)
        trade_off = (
            f"Compared with the simple rule, the recommended policy has {move('holding_cost', 'holding cost')}, {move('ordering_cost', 'ordering cost')} "
            f"and {move('lateness_cost', 'cost of customers kept waiting')} (made-up units), and serves "
            + (f"{abs(served)} percentage points {'fewer' if served < 0 else 'more'} of demand on the day." if served else "the same share of demand on the day.")
        )
        headline = (
            f"Stock plan with money tied up limited to {limit_percent}% of normal{slow}: the recommended policy costs {recommended['total_cost']} "
            f"made-up units on average ({recommended['demand_served_on_the_day_percent']}% of demand served on the day), the simple equal-share rule "
            f"costs {simple['total_cost']}, a saving of {saving}%."
        )
        return {
            "headline": headline,
            "limit_percent": limit_percent,
            "money_limit": limit_money,
            "normal_money_tied_up": _units(self.reference),
            "slowdown": {"extra_delivery_days": extra_delivery_days, "length_days": slowdown_length_days, "starts_in_days": start_in_days} if extra_delivery_days else None,
            "recommended_policy": {
                "tuned_for_limit_percent": int(round(tuned_for * 100)),
                "safety_stock": f"{h.zs} of the textbook amount",
                "batch_size": f"{h.qs} of the economic order quantity",
                "sharing_rule": _SHARING[h.mode],
                "results": recommended,
            },
            "simple_rule": {"description": "textbook formulas, " + _SHARING["proportional"], "results": simple},
            "saving_vs_simple_rule_percent": saving,
            "trade_off": trade_off,
            "advice_note": SAMPLE_NOTE,
            "cost_note": "made-up cost units, only for comparing options. Averages over 16 random delivery scenarios; bad_case_total_cost is the 90th percentile.",
        }
