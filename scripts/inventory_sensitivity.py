"""How much do the results depend on the assumed cost rates? Writes docs/inventory-sensitivity.md.

    .venv/bin/python scripts/inventory_sensitivity.py

One cost rate at a time is moved to a lower and a higher value. For each setting the formulas are tuned again on practice portfolios,
then everything is scored on the same unseen test portfolios as the main comparison. Needs the three agents trained by
scripts/inventory_budget_train.py (they are NOT retrained: they show what happens when the rates differ from what they learned on).
Results are cached per setting, so an interrupted run can be repeated.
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
from copilot.inventory.report_sensitivity import AGENTS, FROZEN, RETUNED, SHARED, URGENT, render  # noqa: E402
from copilot.inventory.sim import Costs  # noqa: E402
from copilot.realdata.paths import data_dir, olist_parquet  # noqa: E402

CONFIGS = [
    ("base", {}),
    ("holding 10% a year", {"holding_rate_year": 0.10}),
    ("holding 50% a year", {"holding_rate_year": 0.50}),
    ("order cost 5", {"order_cost": 5.0}),
    ("order cost 100", {"order_cost": 100.0}),
    ("late unit 0.5% of price a day", {"backorder_rate_day": 0.005}),
    ("late unit 8% of price a day", {"backorder_rate_day": 0.08}),
]
READING_FILE = ROOT / "docs" / "inventory-sensitivity-reading.md"  # hand-written, appended below the generated tables

if __name__ == "__main__":
    started = time.time()
    out = data_dir() / "inventory-budget"
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    train_items, test_items = pr.split_items(ev.load_items(data_dir() / "m5-clean", 300))
    base_tuned = json.loads((out / "tuned.json").read_text())
    agents = {p.stem: PPO.load(p, device="cpu") for p in sorted(out.glob("ppo-seed*.zip"))}
    cache_file = out / "sensitivity.json"
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}

    for name, kw in CONFIGS:
        if name in cache:
            continue
        costs = Costs(**kw)
        cases = pr.test_cases(test_items, pools, costs)
        tuned, scores = {}, {}
        def add(policy, beta, scene, rows):
            scores.setdefault(policy, {}).setdefault(str(beta), {})[scene] = rows
        for beta in pr.BETAS:
            best, top = pr.tune_heuristic(train_items, pools, costs, beta)
            tuned[str(beta)] = {**asdict(best), "rel": top[0][0]}
            frozen = Heuristic(*(base_tuned[str(beta)][k] for k in ("zs", "qs", "mode", "aware")))
            for scene in ("normal", "disrupted"):
                add(SHARED, beta, scene, [pr.score_heuristic(Heuristic(1.0, 1.0, "proportional", 0), c, scene, beta, costs) for c in cases])
                add(URGENT, beta, scene, [pr.score_heuristic(FORMULA, c, scene, beta, costs) for c in cases])
                add(RETUNED, beta, scene, [pr.score_heuristic(best, c, scene, beta, costs) for c in cases])
                add(FROZEN, beta, scene, [pr.score_heuristic(frozen, c, scene, beta, costs) for c in cases])
                for aname, model in agents.items():
                    add(aname, beta, scene, [pr.score_agent(model, c, scene, beta, costs, pools) for c in cases])
        cache[name] = {"tuned": tuned, "scores": scores}
        cache_file.write_text(json.dumps(cache))
        print(f"{name}: done, {time.time() - started:.0f}s", flush=True)

    reading = READING_FILE.read_text().splitlines() if READING_FILE.exists() else ["(reading not written yet)"]
    text = render({n: cache[n]["scores"] for n, _ in CONFIGS}, {n: cache[n]["tuned"] for n, _ in CONFIGS}, CONFIGS, sorted(agents), reading)
    (ROOT / "docs" / "inventory-sensitivity.md").write_text(text)
    print("written docs/inventory-sensitivity.md")
