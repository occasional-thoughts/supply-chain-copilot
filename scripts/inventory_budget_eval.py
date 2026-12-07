"""Score every policy on the unseen test portfolios and write docs/inventory-budget.md.

    .venv/bin/python scripts/inventory_budget_eval.py

Needs agents trained with scripts/inventory_budget_train.py (every ppo-seed*.zip found is scored). Tuning of the formulas runs here
and is cached next to the agents.
"""

import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
from stable_baselines3 import PPO  # noqa: E402

from copilot.inventory import evaluate as ev  # noqa: E402
from copilot.inventory import protocol as pr  # noqa: E402
from copilot.inventory.budget_env import FORMULA  # noqa: E402
from copilot.inventory.leadtimes import build_pools  # noqa: E402
from copilot.inventory.portfolio import Heuristic  # noqa: E402
from copilot.inventory.report_budget import REFERENCE, render  # noqa: E402
from copilot.inventory.sim import Costs  # noqa: E402
from copilot.realdata.paths import data_dir, olist_parquet  # noqa: E402

if __name__ == "__main__":
    started = time.time()
    out = data_dir() / "inventory-budget"
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    costs = Costs()
    train_items, test_items = pr.split_items(ev.load_items(data_dir() / "m5-clean", 300))
    cases = pr.test_cases(test_items, pools, costs)

    cache = out / "tuned.json"
    tuned = json.loads(cache.read_text()) if cache.exists() else {}
    for beta in pr.BETAS:
        if str(beta) not in tuned:
            best, top = pr.tune_heuristic(train_items, pools, costs, beta)
            tuned[str(beta)] = {**asdict(best), "rel": top[0][0]}
            print(f"tuned beta={beta}: {best} ({time.time() - started:.0f}s)", flush=True)
    cache.write_text(json.dumps(tuned, indent=1))

    scores: dict = {}
    def add(name, beta, scene, rows):
        scores.setdefault(name, {}).setdefault(str(beta), {})[scene] = rows

    for beta in pr.BETAS:
        t = tuned[str(beta)]
        tuned_h = Heuristic(t["zs"], t["qs"], t["mode"], t["aware"])
        for scene in ("normal", "disrupted"):
            add("formulas, shared equally", beta, scene, [pr.score_heuristic(Heuristic(1.0, 1.0, "proportional", 0), c, scene, beta, costs) for c in cases])
            add("formulas, most urgent first", beta, scene, [pr.score_heuristic(FORMULA, c, scene, beta, costs) for c in cases])
            add(REFERENCE, beta, scene, [{**pr.score_heuristic(tuned_h, c, scene, beta, costs), "reference": c.reference} for c in cases])
    print(f"heuristics scored, {time.time() - started:.0f}s", flush=True)

    agents = []
    for path in sorted(out.glob("ppo-seed*.zip")):
        name = f"learning agent, training run {path.stem.replace('ppo-seed', '')}"
        model = PPO.load(path, device="cpu")
        for beta in pr.BETAS:
            for scene in ("normal", "disrupted"):
                add(name, beta, scene, [pr.score_agent(model, c, scene, beta, costs, pools) for c in cases])
        agents.append(name)
        print(f"{name} scored, {time.time() - started:.0f}s", flush=True)

    (out / "scores.json").write_text(json.dumps(scores))
    text = render(scores, tuned, agents, pools.summary)
    (ROOT / "docs" / "inventory-budget.md").write_text(text)
    print(text)
