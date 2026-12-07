#!/usr/bin/env bash
# Start the mock ERP (port 8100) and the Copilot API + web UI (port 8000) for local use.
# Needs Ollama running for the assistant (ollama serve); everything else works without it.
# Usage:  scripts/dev_up.sh        (stop with Ctrl-C)
#
# First run: creates .env.local with random secrets and three demo users (viewer, planner, approver).
# Their passwords are in .env.local (never committed). Read one with:  grep PASSWORD_DEMO_APPROVER .env.local
set -euo pipefail
cd "$(dirname "$0")/.."

export COPILOT_DB_PATH="${COPILOT_DB_PATH:-copilot.db}"
.venv/bin/python scripts/dev_bootstrap.py
set -a
# shellcheck disable=SC1091
source .env.local
set +a
export COPILOT_STOCK_ADVISOR="${COPILOT_STOCK_ADVISOR:-1}"  # the stock advice tool; needs the M5 + Olist data folder, otherwise it is simply not offered
export ERP_BASE_URL="${ERP_BASE_URL:-http://127.0.0.1:8100}"
# Storage: SQLite file by default. For PostgreSQL: docker compose up -d db; alembic upgrade head; then set
#   COPILOT_DATABASE_URL=postgresql+psycopg://copilot:copilot_dev@127.0.0.1:5434/copilot

.venv/bin/uvicorn mock_erp.app:app --port 8100 --log-level warning &
ERP_PID=$!
trap 'kill $ERP_PID 2>/dev/null || true' EXIT
sleep 2
echo "Open http://127.0.0.1:8000/  and log in as demo-approver / demo-planner / demo-viewer"
.venv/bin/uvicorn copilot.api.app:app --port 8000 --log-level warning
