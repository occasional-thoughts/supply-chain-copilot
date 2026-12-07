#!/usr/bin/env bash
# Rebuild everything from the downloaded M5 files: Parquet, cleaning + data quality report, forecast evaluation.
# Needs the files in $COPILOT_DATA_DIR/m5-raw (default ~/Downloads/supply-chain-copilot-data/m5-raw; see DATA.md).
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/python scripts/m5_to_parquet.py
.venv/bin/python scripts/m5_clean.py
.venv/bin/python scripts/m5_forecast_eval.py   # about 10 minutes (Holt-Winters is slow)
.venv/bin/python scripts/run_real_demand_demo.py
