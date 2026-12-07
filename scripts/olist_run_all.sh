#!/usr/bin/env bash
# Rebuild everything from the Olist files: Parquet, cleaning + data quality report, delivery analysis, slowdown demo.
# Needs the CSV files in $COPILOT_DATA_DIR/olist-raw (default ~/Downloads/supply-chain-copilot-data/olist-raw; see DATA.md).
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/python scripts/olist_build.py
.venv/bin/python scripts/olist_report.py > /dev/null
.venv/bin/python scripts/run_olist_shock.py > /dev/null
echo "wrote docs/olist-data-quality-report.md, docs/olist-delivery-analysis.md, docs/olist-shock-demo.md"
