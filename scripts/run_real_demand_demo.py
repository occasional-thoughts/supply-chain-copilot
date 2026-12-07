"""Run the planner on the synthetic supply chain with REAL (M5) demand, and compare with the all-synthetic run.

Usage: .venv/bin/python scripts/run_real_demand_demo.py
Needs the cleaned M5 data (scripts/m5_to_parquet.py then scripts/m5_clean.py). Structure (suppliers, BOM, lead times,
stock) is synthetic in both columns; only demand differs. Prints aggregate numbers and the product-to-series mapping.
"""

import statistics
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from copilot.data import generate_dataset  # noqa: E402
from copilot.planning import plan  # noqa: E402
from copilot.realdata.mapping import build_real_demand  # noqa: E402
from copilot.realdata.paths import data_dir  # noqa: E402
from copilot.scenarios import PortClosure  # noqa: E402


def kpis(ds):
    k = plan(ds).kpis()
    return int(k["orders_late"]), 100 * k["on_time_rate"], int(k["total_late_days"])


def closure(ds, port, days):
    return plan(PortClosure(port, ds.plan_start, days).apply(ds)).kpis()


def main() -> None:
    real = build_real_demand(data_dir() / "m5-clean")
    synthetic, mixed = generate_dataset(seed=42), generate_dataset(seed=42, real_demand=real)
    print(f"real demand: {len(real.series_ids)} series sampled from {real.eligible:,} eligible; stores used: {sorted(set(real.stores))}")
    weekly = [sum(h) / len(h) for h in real.history]
    print(f"real weekly units per product: median {statistics.median(weekly):.0f}, range {min(weekly):.0f} to {max(weekly):.0f}")
    zero_weeks = sum(1 for h in real.history for u in h if u == 0) / sum(len(h) for h in real.history)
    print(f"weeks with zero demand in the history: {100 * zero_weeks:.1f}%")
    print(f"customer orders: synthetic {len(synthetic.customer_orders):,}, with real demand {len(mixed.customer_orders):,}")
    print()
    print(f"{'':34s}{'synthetic demand':>20s}{'real demand':>16s}")
    for label, a, b in (("baseline: late orders / on time %", kpis(synthetic), kpis(mixed)),):
        print(f"{label:34s}{a[0]:>10d} / {a[1]:5.1f}%{b[0]:>8d} / {b[1]:5.1f}%")
    for port, days in (("Chennai", 10), ("Chennai", 20), ("Chennai", 30)):
        a, b = closure(synthetic, port, days), closure(mixed, port, days)
        print(f"{f'{port} closed {days} days: late / on time %':34s}{int(a['orders_late']):>10d} / {100 * a['on_time_rate']:5.1f}%{int(b['orders_late']):>8d} / {100 * b['on_time_rate']:5.1f}%")
    print("\nproduct -> M5 series")
    for product, sid in real.mapping()[:5]:
        print(f"  {product} -> {sid}")
    print("  ...")


if __name__ == "__main__":
    main()
