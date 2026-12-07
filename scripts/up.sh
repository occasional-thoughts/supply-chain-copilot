#!/usr/bin/env bash
# One command to get everything running:  scripts/up.sh
#
# Needs only Docker (with Compose). On the first run it makes .env (random secrets, owner-only, never committed), builds the
# image, starts the database, the mock ERP, the API with its web page, Prometheus, Grafana and the backup job, creates three
# demo users, and runs a smoke test against the running system.
#
#   scripts/up.sh            start (or update) everything
#   scripts/up.sh --test     also run the whole test suite in a container
#   scripts/up.sh --down     stop everything (data stays); add -v to docker compose down to delete the data too
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "--down" ]; then docker compose down; exit 0; fi

random() { python3 -c "import secrets,sys; print(secrets.token_urlsafe(int(sys.argv[1])))" "$1"; }

if [ ! -f .env ]; then
  echo "== first run: creating .env with random secrets"
  ( umask 077
    {
      echo "# Created by scripts/up.sh. Secrets for docker compose. Never commit this file."
      echo "COPILOT_PG_PASSWORD=$(random 24)"
      echo "COPILOT_JWT_SECRET=$(random 48)"
      echo "ERP_API_KEY=$(random 24)"
      echo "METRICS_TOKEN=$(random 24)"
      echo "GRAFANA_ADMIN_PASSWORD=$(random 18)"
      echo "DEMO_PASSWORD=$(random 12)-Aa1"
    } > .env )
fi
# Prometheus reads the metrics token from a file (so it is not written into its config).
mkdir -p .secrets
( umask 077; grep '^METRICS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' > .secrets/metrics_token )

echo "== building and starting"
docker compose up -d --build --wait --wait-timeout 240

echo "== demo users (development only)"
demo_password="$(grep '^DEMO_PASSWORD=' .env | cut -d= -f2-)"
for pair in "demo-viewer:viewer" "demo-planner:planner" "demo-approver:approver"; do
  name="${pair%%:*}"; role="${pair##*:}"
  docker compose exec -T api python -c "
import os, sys
from copilot.api.repository import Repository, UserExists
from copilot.api.users import create_user
repo = Repository(os.environ['COPILOT_DATABASE_URL'])
try:
    create_user(repo, '$name', sys.argv[1], '$role'); print('   created $name ($role)')
except UserExists:
    print('   $name exists')
" "$demo_password"
done

echo "== smoke test"
py=python3; [ -x .venv/bin/python ] && py=.venv/bin/python
"$py" scripts/smoke.py

if [ "${1:-}" = "--test" ]; then
  echo "== running the test suite in a container"
  docker compose --profile test run --rm --build tests
fi

cat <<MSG

Everything is up (all ports on 127.0.0.1 only):
  Web page and API   http://127.0.0.1:8000/        log in as demo-approver / demo-planner / demo-viewer
  API reference      http://127.0.0.1:8000/docs
  Prometheus         http://127.0.0.1:9090/        (alert rules on /alerts)
  Grafana            http://127.0.0.1:${GRAFANA_PORT:-3030}/        user admin
Passwords are in .env:  grep DEMO_PASSWORD .env   and   grep GRAFANA_ADMIN_PASSWORD .env
Stop with:  scripts/up.sh --down
MSG
