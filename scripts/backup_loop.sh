#!/usr/bin/env bash
# The scheduler for the "backup" container: back up now, then every BACKUP_EVERY_HOURS. A failed backup is logged and
# retried at the next turn; it never stops the loop (and `docker compose ps` / the logs show it).
set -uo pipefail
every="${BACKUP_EVERY_HOURS:-24}"
while true; do
  if ! /scripts/backup.sh; then
    echo '{"event":"backup_failed"}'
  fi
  sleep "$((every * 3600))"
done
