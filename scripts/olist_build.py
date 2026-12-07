"""Olist: CSV to Parquet, then check and clean into one table of delivered orders, and write the data quality report.

    .venv/bin/python scripts/olist_build.py

Needs the nine CSV files from the Kaggle download in $COPILOT_DATA_DIR/olist-raw (see DATA.md). Writes Parquet next to them
(outside the repository) and the aggregate-only report to docs/olist-data-quality-report.md (counts, no rows of data).
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from copilot.realdata import olist  # noqa: E402
from copilot.realdata.paths import olist_parquet, olist_raw  # noqa: E402

if __name__ == "__main__":
    started = time.time()
    for name, n in olist.to_parquet(olist_raw(), olist_parquet()).items():
        print(f"{name:<10} {n:>10,} rows")
    try:
        result = olist.build_deliveries(olist_parquet(), olist_parquet())
    except olist.DataContractError as exc:
        raise SystemExit(f"STOPPED: {exc}")
    for r in result.rules:
        print(f"{r.name:<30} {r.orders:>8,} orders")
    print(f"kept {result.profile['orders']:,} of {result.profile['orders_in']:,} orders; checks passed: {sum(c.passed for c in result.checks)} of {len(result.checks)}")
    report = olist.render_report(result)
    (olist_parquet() / "data_quality_report.md").write_text(report)
    (ROOT / "docs" / "olist-data-quality-report.md").write_text(report)
    print(f"done in {time.time() - started:.0f}s; report: {ROOT / 'docs' / 'olist-data-quality-report.md'}")
