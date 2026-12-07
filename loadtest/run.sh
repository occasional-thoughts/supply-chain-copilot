#!/usr/bin/env bash
# Step through increasing numbers of simulated people and record latency and failures for each step.
#   loadtest/run.sh                     steps 1 5 10 25 50 100 users, 45 s each
#   loadtest/run.sh "5 20" 30           your own steps, seconds per step
# Writes loadtest/results/<time>/ with locust CSVs and a docker stats snapshot per step. Needs scripts/up.sh running.
set -euo pipefail
cd "$(dirname "$0")/.."
steps="${1:-1 5 10 25 50 100}"
secs="${2:-45}"
out="loadtest/results/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"

echo "== raising the per-address rate limits for the test (they would cut the test off at 5 requests a second)"
COPILOT_RATE_IP_PER_MINUTE=100000000 COPILOT_RATE_LOGIN_PER_MINUTE=100000000 docker compose up -d --wait api >/dev/null
trap 'echo "== putting the default limits back"; docker compose up -d --wait api >/dev/null' EXIT

for users in $steps; do
  echo "== $users users for ${secs}s"
  ( sleep $((secs - 8)); docker stats --no-stream --format '{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}}' > "$out/docker-stats-$users.txt" ) &
  .venv/bin/locust -f loadtest/locustfile.py --headless --host http://127.0.0.1:8000 \
    -u "$users" -r "$users" -t "${secs}s" --reset-stats --csv "$out/users-$users" --only-summary 2>&1 | grep -E "Aggregated|failures" | tail -2 || true
  wait
done
echo "results in $out"
