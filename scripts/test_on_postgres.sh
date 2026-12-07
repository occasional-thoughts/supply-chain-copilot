#!/usr/bin/env bash
# Run the API and database tests on the project's PostgreSQL (docker compose -f docker-compose.dev-db.yml up -d first).
# Uses a separate database, copilot_test, so the development database is never wiped.
set -euo pipefail
cd "$(dirname "$0")/.."
PW="${COPILOT_PG_PASSWORD:-copilot_dev}"
docker exec copilot_pg psql -U copilot -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='copilot_test'" | grep -q 1 \
  || docker exec copilot_pg psql -U copilot -d postgres -c "CREATE DATABASE copilot_test"
export COPILOT_TEST_DATABASE_URL="postgresql+psycopg://copilot:${PW}@127.0.0.1:5434/copilot_test"
COPILOT_DATABASE_URL="$COPILOT_TEST_DATABASE_URL" .venv/bin/alembic upgrade head
.venv/bin/python -m pytest tests/test_api.py tests/test_chat_and_ui.py tests/test_database.py tests/test_security.py -q "$@"
