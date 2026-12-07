#!/usr/bin/env bash
# Dependency and code scans. Exit code 0 only if both are clean. Run from anywhere:  scripts/security_scan.sh
#
# 1. pip-audit: do any installed packages have a published vulnerability? (asks the PyPI advisory database;
#    it sends package names and versions, nothing from this project's data)
# 2. bandit on the code that handles web requests: no finding of medium severity or worse.
# 3. bandit on everything else (offline data preparation and scripts), medium or worse, except B608.
#    B608 ("SQL built from strings") fires on the DuckDB queries in src/copilot/realdata: their text is built from local
#    file paths and numeric constants given by the person running the script, never from a web request.
#    docs/security-week4.md explains this; the request-handling code in step 2 has no exception.
set -euo pipefail
cd "$(dirname "$0")/.."
BIN="${VENV_BIN:-.venv/bin}"   # CI sets VENV_BIN to the directory holding pip-audit and bandit
echo "== pip-audit (installed packages) =="
"$BIN/pip-audit" --progress-spinner off --skip-editable
echo "== bandit: request-handling code =="
"$BIN/bandit" -q -r src/copilot/api src/copilot/scenarios src/copilot/agent src/copilot/web_common.py mock_erp -ll
echo "== bandit: offline code (B608 skipped, see header) =="
"$BIN/bandit" -q -r src scripts -ll -s B608
echo "all scans clean"
