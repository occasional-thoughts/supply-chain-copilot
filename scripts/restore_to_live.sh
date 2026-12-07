#!/usr/bin/env bash
# Put a backup back as the LIVE database. This replaces what the API sees, so it asks you to type the word "restore".
#
#   scripts/restore_to_live.sh                   restore the newest backup
#   scripts/restore_to_live.sh copilot-<stamp>.dump   restore a named one (see: docker compose exec backup ls /backups)
#
# What it does, in this order, so that a mistake is recoverable:
#   1. checks the backup's SHA-256
#   2. stops the API (so nothing writes while the swap happens)
#   3. restores the backup into a NEW database, copilot_restoring
#   4. renames the current database to copilot_before_restore_<time> (kept, not deleted) and the new one to copilot
#   5. starts the API and checks /health
# Everything written after the backup was taken is not in the restored database: that is the cost of a restore. The old
# database stays until you drop it by hand (the last line printed says how).
set -euo pipefail
cd "$(dirname "$0")/.."
compose() { docker compose "$@"; }
in_backup() { compose exec -T backup "$@" </dev/null; }  # </dev/null: exec would otherwise swallow the answer typed below

name="${1:-}"
if [ -z "$name" ]; then name="$(in_backup bash -c 'ls -1t /backups/copilot-*.dump | head -1' | tr -d '\r' | xargs basename)"; fi
[ -n "$name" ] || { echo "no backup found"; exit 1; }
echo "backup to restore: $name"
printf 'This replaces the live database with that backup. Type "restore" to go on: '
read -r answer
[ "$answer" = "restore" ] || { echo "not confirmed, nothing changed"; exit 1; }

echo "== 1. checksum"
in_backup bash -c "cd /backups && sha256sum -c '$name.sha256'"

echo "== 2. stopping the API"
compose stop api >/dev/null

echo "== 3. restoring into a new database"
in_backup psql -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS copilot_restoring" -c "CREATE DATABASE copilot_restoring"
in_backup pg_restore --exit-on-error --no-owner -d copilot_restoring "/backups/$name"

echo "== 4. swapping"
old="copilot_before_restore_$(date -u +%Y%m%dT%H%M%SZ)"
# nobody may be connected to a database being renamed; the API is stopped, the backup job only connects while dumping
in_backup psql -d postgres -v ON_ERROR_STOP=1 -q \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('copilot','copilot_restoring') AND pid <> pg_backend_pid()" >/dev/null
in_backup psql -d postgres -v ON_ERROR_STOP=1 -q -c "ALTER DATABASE copilot RENAME TO $old" -c "ALTER DATABASE copilot_restoring RENAME TO copilot"

echo "== 5. starting the API"
compose up -d --wait api >/dev/null
code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health || true)"
echo "/health answers $code"
echo "The database as it was before the restore is kept as $old."
echo "When you are sure you do not need it:  docker compose exec backup psql -d postgres -c 'DROP DATABASE $old'"
[ "$code" = 200 ]
