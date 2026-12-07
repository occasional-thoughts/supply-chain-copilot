"""Follow-up experiment 2: how low can a plain formula go? A much wider search than the main comparison.

    .venv/bin/python scripts/inventory_followup_tune.py <beta>        # one of 0.5, 0.7, 0.9; about 5 minutes

144 buffer/batch pairs x 2 sharing rules x 2 (learn lead times or not) = 576 settings, scored on 120 practice portfolios (the main
comparison used 64 settings on 30). Writes tuned_wide-<beta>.json next to the agents. Practice data only: no test portfolio is touched.
"""

import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from copilot.inventory import evaluate as ev  # noqa: E402
from copilot.inventory import protocol as pr  # noqa: E402
from copilot.inventory.leadtimes import build_pools  # noqa: E402
from copilot.inventory.sim import Costs  # noqa: E402
from copilot.realdata.paths import data_dir, olist_parquet  # noqa: E402

if __name__ == "__main__":
    beta = float(sys.argv[1])
    started = time.time()
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    train_items, _ = pr.split_items(ev.load_items(data_dir() / "m5-clean", 300))
    best, top = pr.tune_heuristic(train_items, pools, Costs(), beta, zs_grid=pr.WIDE_ZS_GRID, qs_grid=pr.WIDE_QS_GRID, n_portfolios=pr.WIDE_PORTFOLIOS)
    out = data_dir() / "inventory-budget" / f"tuned_wide-{beta}.json"
    out.write_text(json.dumps({**asdict(best), "rel": top[0][0], "top5": [[r, asdict(h)] for r, h in top]}, indent=1))
    print(f"beta {beta}: {best}, practice cost {top[0][0]} of untuned, {time.time() - started:.0f}s", flush=True)
