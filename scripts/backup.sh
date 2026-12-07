#!/usr/bin/env bash
# One backup of the Copilot database: a pg_dump in custom format (compressed, restorable table by table), written to a
# temporary name and renamed only when complete, so a half-written file never looks like a backup. A SHA-256 file sits
# next to it. Old backups beyond BACKUP_KEEP are deleted.
#
# Reads the standard PG* environment (PGHOST, PGUSER, PGPASSWORD, PGDATABASE) plus BACKUP_DIR and BACKUP_KEEP.
# Run by backup_loop.sh inside the "backup" container; can also be run by hand:
#   docker compose exec backup /scripts/backup.sh
set -euo pipefail
dir="${BACKUP_DIR:-/backups}"
keep="${BACKUP_KEEP:-14}"
umask 077   # backups hold password hashes and webhook secrets: owner only
mkdir -p "$dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
final="$dir/copilot-$stamp.dump"
pg_dump --format=custom --no-owner --file "$final.partial"
mv "$final.partial" "$final"
( cd "$dir" && sha256sum "$(basename "$final")" > "$(basename "$final").sha256" )
echo "{\"event\":\"backup_done\",\"file\":\"$final\",\"bytes\":$(wc -c < "$final")}"
# keep the newest $keep dumps
ls -1t "$dir"/copilot-*.dump 2>/dev/null | tail -n +"$((keep + 1))" | while read -r old; do
  rm -f "$old" "$old.sha256"
  echo "{\"event\":\"backup_pruned\",\"file\":\"$old\"}"
done
