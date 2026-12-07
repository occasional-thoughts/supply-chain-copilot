"""Score the ordering policies on real demand and real delivery-time spread. Writes docs/inventory-baselines.md.

    .venv/bin/python scripts/inventory_baselines.py [number of items, default 300]

Needs M5 (scripts/m5_run_all.sh) and Olist (scripts/olist_run_all.sh) to have been run.
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from copilot.inventory import evaluate as ev  # noqa: E402
from copilot.inventory.leadtimes import build_pools  # noqa: E402
from copilot.inventory.report import render  # noqa: E402
from copilot.inventory.sim import Costs  # noqa: E402
from copilot.realdata.paths import data_dir, olist_parquet  # noqa: E402

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    started = time.time()
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    items = ev.load_items(data_dir() / "m5-clean", n)
    costs = Costs()
    per_item = {}
    for i, item in enumerate(items):
        per_item[item.id] = ev.evaluate_item(item, pools, costs, seed=1000 + i)
        if (i + 1) % 25 == 0:
            print(f"{i + 1}/{len(items)} items, {time.time() - started:.0f}s", flush=True)
    out = data_dir() / "inventory-results.json"
    out.write_text(json.dumps(per_item))
    meta = {i.id: {"category": i.category, "price": i.price, "lead": i.base_lead, "mean_demand": float(i.demand[-ev.TEST_DAYS:].mean())} for i in items}
    text = render(per_item, meta, pools, costs)
    (ROOT / "docs" / "inventory-baselines.md").write_text(text)
    print(text)
