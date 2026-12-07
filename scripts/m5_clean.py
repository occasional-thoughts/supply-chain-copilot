"""Check and clean the M5 data and write the data quality report. Usage: .venv/bin/python scripts/m5_clean.py

Reads the Parquet files made by scripts/m5_to_parquet.py. Writes demand_clean.parquet and cleaning_log.json next to them
(outside the repository), and the aggregate-only report to docs/data-quality-report.md (counts, no rows of data).
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from copilot.realdata.clean import DataContractError, clean  # noqa: E402
from copilot.realdata.paths import data_dir, m5_parquet  # noqa: E402
from copilot.realdata.quality import render_report  # noqa: E402

if __name__ == "__main__":
    started = time.time()
    out = data_dir() / "m5-clean"
    try:
        result = clean(m5_parquet(), out)
    except DataContractError as exc:
        raise SystemExit(f"STOPPED: {exc}")
    report = render_report(result)
    (out / "data_quality_report.md").write_text(report)
    (ROOT / "docs" / "data-quality-report.md").write_text(report)
    for r in result.rules:
        print(f"{r.rule:<18} {r.action:<15} {r.rows:>12,} rows {r.series:>7,} series {r.units:>10,} units")
    print(f"checks passed: {sum(c.passed for c in result.checks)} of {len(result.checks)}; done in {time.time() - started:.0f}s")
    print(f"report: {ROOT / 'docs' / 'data-quality-report.md'}")
