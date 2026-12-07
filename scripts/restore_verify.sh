#!/usr/bin/env bash
# Prove that a backup can actually be restored: restore it into a FRESH database and compare it with the live one.
#
#   scripts/restore_verify.sh            take a new backup now, restore it, compare, clean up
#   scripts/restore_verify.sh --latest   restore the newest existing backup instead (live data may have moved on since,
#                                        so row differences are then expected and are only reported, not an error)
#   scripts/restore_verify.sh --keep     leave the restored database (copilot_restore_check) in place for inspection
#
# A backup you have never restored is a hope, not a backup. Checks: the SHA-256 file matches; pg_restore finishes without
# error; every table has the same row count and the same content fingerprint as the live database; and the API's own
# repository code can read the restored database. The live database is only ever read.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=fresh; keep=no
for arg in "$@"; do case "$arg" in --latest) mode=latest ;; --keep) keep=yes ;; *) echo "unknown option $arg"; exit 2 ;; esac; done

compose() { docker compose "$@"; }
in_backup() { compose exec -T backup "$@"; }
TABLES="alembic_version scenarios events webhooks meta users security_events"
RESTORED=copilot_restore_check

if [ "$mode" = fresh ]; then
  echo "== taking a backup now"
  in_backup /scripts/backup.sh | tail -3
fi
latest="$(in_backup bash -c 'ls -1t /backups/copilot-*.dump | head -1' | tr -d '\r')"
[ -n "$latest" ] || { echo "no backup found"; exit 1; }
echo "== restoring $latest"

echo "== 1. checksum"
in_backup bash -c "cd /backups && sha256sum -c $(basename "$latest").sha256"

echo "== 2. restore into a fresh database ($RESTORED)"
in_backup psql -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS $RESTORED" -c "CREATE DATABASE $RESTORED"
in_backup pg_restore --exit-on-error --no-owner -d "$RESTORED" "$latest"

fingerprint() {  # row count and a hash of every row's text, per table, for one database
  local db="$1" t
  for t in $TABLES; do
    printf '%s ' "$t"
    in_backup psql -d "$db" -At -F ' ' -c "SELECT count(*), coalesce(md5(string_agg(x::text, '|' ORDER BY x::text)), '-') FROM $t x"
  done
}
echo "== 3. compare every table with the live database"
fingerprint copilot > /tmp/fp_live.$$
fingerprint "$RESTORED" > /tmp/fp_restored.$$
cat /tmp/fp_restored.$$
status=0
if diff -u /tmp/fp_live.$$ /tmp/fp_restored.$$ > /tmp/fp_diff.$$; then
  echo "   identical to the live database"
else
  if [ "$mode" = fresh ]; then echo "   DIFFERENT (and this was a fresh backup):"; cat /tmp/fp_diff.$$; status=1
  else echo "   differs from the live database (expected: the live data changed after this backup):"; cat /tmp/fp_diff.$$; fi
fi

echo "== 4. can the API's own code read the restored database?"
compose run --rm --no-deps -T -e "COPILOT_DATABASE_URL=postgresql+psycopg://copilot:$(grep '^COPILOT_PG_PASSWORD=' .env | cut -d= -f2-)@db:5432/$RESTORED" api python -c "
import os
from copilot.api.repository import Repository
r = Repository(os.environ['COPILOT_DATABASE_URL'])
print('   users:', len(r.list_users()), ' webhooks:', len(r.list_webhooks()), ' security events:', len(r.list_security_events()), ' saved state:', r.has_saved_state())
"

if [ "$keep" = no ]; then
  in_backup psql -d postgres -q -c "DROP DATABASE $RESTORED"
  echo "== cleaned up ($RESTORED dropped)"
fi
rm -f /tmp/fp_live.$$ /tmp/fp_restored.$$ /tmp/fp_diff.$$
[ $status = 0 ] && echo "RESTORE VERIFIED" || { echo "RESTORE CHECK FAILED"; exit 1; }
