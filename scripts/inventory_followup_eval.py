"""Score the two follow-up experiments on the unseen test portfolios and write docs/inventory-budget-followup.md.

    .venv/bin/python scripts/inventory_followup_eval.py

Needs tuned_wide-<beta>.json (inventory_followup_tune.py) and ppo-tuned-seed*.zip (inventory_followup_train.py).
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
from stable_baselines3 import PPO  # noqa: E402

from copilot.inventory import evaluate as ev  # noqa: E402
from copilot.inventory import protocol as pr  # noqa: E402
from copilot.inventory.leadtimes import build_pools  # noqa: E402
from copilot.inventory.portfolio import Heuristic  # noqa: E402
from copilot.inventory.report_budget import REFERENCE, render_followup  # noqa: E402
from copilot.inventory.sim import Costs  # noqa: E402
from copilot.realdata.paths import data_dir, olist_parquet  # noqa: E402

READING_FILE = ROOT / "docs" / "inventory-budget-followup-reading.md"  # hand-written, appended below the generated tables

if __name__ == "__main__":
    started = time.time()
    out = data_dir() / "inventory-budget"
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    costs = Costs()
    _, test_items = pr.split_items(ev.load_items(data_dir() / "m5-clean", 300))
    cases = pr.test_cases(test_items, pools, costs)
    tuned = json.loads((out / "tuned.json").read_text())
    wide = {b: json.loads((out / f"tuned_wide-{b}.json").read_text()) for b in pr.BETAS}
    bases = {float(b): Heuristic(t["zs"], t["qs"], t["mode"], t["aware"]) for b, t in tuned.items()}
    old = json.loads((out / "scores.json").read_text())

    scores: dict = {}
    def add(name, beta, scene, rows):
        scores.setdefault(name, {}).setdefault(str(beta), {})[scene] = rows

    WIDE = "tuned formulas, wide search (576 settings)"
    settings = []
    for beta in pr.BETAS:
        t, w = tuned[str(beta)], wide[beta]
        settings.append(dict(beta=beta, search="64 settings, 30 portfolios", **{k: t[k] for k in ("zs", "qs", "mode", "aware", "rel")}))
        settings.append(dict(beta=beta, search="576 settings, 120 portfolios", **{k: w[k] for k in ("zs", "qs", "mode", "aware", "rel")}))
        for scene in ("normal", "disrupted"):
            h = Heuristic(t["zs"], t["qs"], t["mode"], t["aware"])
            hw = Heuristic(w["zs"], w["qs"], w["mode"], w["aware"])
            add(REFERENCE, beta, scene, [{**pr.score_heuristic(h, c, scene, beta, costs), "reference": c.reference} for c in cases])
            add(WIDE, beta, scene, [pr.score_heuristic(hw, c, scene, beta, costs) for c in cases])
            for name, rows in old.items():  # the main comparison's agents, for context
                if name.startswith("learning agent"):
                    add(name.replace("learning agent", "agent on untuned formula"), beta, scene, rows[str(beta)][scene])
    print(f"formulas scored, {time.time() - started:.0f}s", flush=True)

    mine = []
    for path in sorted(out.glob("ppo-tuned-seed*.zip")):
        name = f"agent on tuned formula, run {path.stem.replace('ppo-tuned-seed', '')}"
        model = PPO.load(path, device="cpu")
        for beta in pr.BETAS:
            for scene in ("normal", "disrupted"):
                add(name, beta, scene, [pr.score_agent(model, c, scene, beta, costs, pools, bases=bases) for c in cases])
        mine.append(name)
        print(f"{name} scored, {time.time() - started:.0f}s", flush=True)

    (out / "followup-scores.json").write_text(json.dumps(scores))
    order = [REFERENCE, WIDE, *mine, *sorted(n for n in scores if n.startswith("agent on untuned"))]
    reading = READING_FILE.read_text().splitlines() if READING_FILE.exists() else ["(reading not written yet)"]
    text = render_followup(scores, order, settings, reading)
    (ROOT / "docs" / "inventory-budget-followup.md").write_text(text)
    print(text)
