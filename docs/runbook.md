# Runbook

What to do when something is wrong with the running system. Written for whoever is on call, who may not have seen this project before.

Every procedure is marked:

- **Drilled**: I broke it on purpose on 7 Dec 2026 and followed the steps; the output below is what happened.
- **Not drilled**: written from reading the code and the tools' documentation. Follow it, but expect to correct it, and fix this page afterwards.

There is no on-call rota, no pager and no support contact in this project, so none is listed. Alert rules exist (see
`ops/prometheus/alerts.yml`) but nothing sends them anywhere: someone has to look at Prometheus (http://127.0.0.1:9090/alerts).

## Where to look first

| What | Where |
|---|---|
| Is it up? | `docker compose ps` (everything `healthy` or `Up`), `curl -s http://127.0.0.1:8000/health` (200 and `"database":"ok"`; 503 means the database is unreachable) |
| Dashboard | Grafana, http://127.0.0.1:3030 (user `admin`, password is `GRAFANA_ADMIN_PASSWORD` in `.env`), dashboard "Copilot" |
| Alerts | Prometheus, http://127.0.0.1:9090/alerts |
| Logs | `docker compose logs --tail 100 api` (also `erp`, `db`, `backup`). One JSON object per line. Every request has a `request_id`, also returned to the caller in the `x-request-id` header, so a user's complaint can be matched to one log line |
| Who did what | the audit tables: `GET /security-events` (logins, refusals) and the scenario event log, approver role needed |

Useful log searches (the logs are JSON, so `grep` works):

```bash
docker compose logs api | grep '"status": 5'                 # server errors
docker compose logs api | grep '"request_id": "<id>"'         # everything about one request
docker compose logs api | grep '"event": "request"' | grep '"status": 429'   # people being rate limited
```

Passwords, tokens and request bodies are never logged. If you find one in a log, that is a bug: record it and rotate the secret.

## 0. A service is down (not drilled)

Alert `ServiceDown`: Prometheus cannot scrape a service for a minute. `docker compose ps` shows which one; then go to section 1 (db), 2 (erp) or 3 (api). A container that is `Up` but not scraped may have a wrong `METRICS_TOKEN` (section 10).

## 1. The database is down (drilled)

Symptoms: `/health` answers 503; every call that needs the database answers 503 with `database_unavailable`; alert `DatabaseUnreachable` fires after 30 seconds; the "database up" gauge (`copilot_database_up`) is 0.

What I did: `docker compose stop db`. `/health` went to 503, API calls got a clean 503 `database_unavailable` (not a 500 or a hang), and the API container stayed alive. After `docker compose start db` the API worked again without a restart. I did not time the recovery and did not wait to watch the alert fire.

Steps:

1. `docker compose ps db`. If it is not running: `docker compose start db`, then `docker compose logs --tail 50 db`.
2. If it keeps stopping, look for a full disk (section 7) or a corrupted volume (section 6).
3. When `db` is healthy, `curl http://127.0.0.1:8000/health` should say 200 again. No API restart is needed.

Nothing is lost by the database being down: scenarios already saved are on disk. Requests made during the outage were refused,
not half-saved.

## 2. The ERP is down (drilled)

Symptoms: loading or refreshing the baseline fails with 503 `erp_unavailable`; alert `ErpLoadsFailing` after a failed load. Scenarios
already built from a loaded baseline keep working; only a baseline refresh needs the ERP.

What I did: `docker compose stop erp`. A refresh gave 503 `erp_unavailable` with a readable message, reading existing scenarios
still worked, `copilot_erp_loads_total{result="failed"}` went up. After `docker compose start erp` a refresh succeeded without restarting the API.

Steps: `docker compose ps erp`, `docker compose logs --tail 50 erp`, `docker compose start erp`. In a real deployment the ERP is the
customer's system, not a container: the question is then whether the API's `ERP_BASE_URL` and `ERP_API_KEY` are still right and the ERP is reachable from the API container.

## 3. The API will not start (not drilled)

`docker compose ps` shows `api` restarting or exited. Run `docker compose logs --tail 50 api`.

- It refuses to start without `COPILOT_JWT_SECRET` or with one shorter than 32 characters. The log says which. Fix `.env`, then
  `docker compose up -d api`.
- `migrate` must have exited with code 0 first (`docker compose ps -a migrate`). If it failed, `docker compose logs migrate`: a failed
  schema migration is the likeliest cause. Do not edit the database by hand to get past it; fix the migration or restore (section 6).
- The database password in `.env` must match the one the database was created with. `.env` was changed after the first run?
  Change it back, or reset the stack (`docker compose down -v`, which DELETES the data: only on a test system).

## 4. Many 500 errors (not drilled)

Alert `HighServerErrorRate` (more than 5% of requests answer 5xx).

1. `docker compose logs api | grep '"status": 5'`. A burst of 503 `database_unavailable` or `erp_unavailable` is section 1 or 2, not a bug.
2. A 500 is always a bug in the code: the log line has a `request_id`; find the other lines with that id, which include the
   traceback. Copy the id and the time into an issue; the request body is not logged, so ask the user what they did.
3. If it began right after a deploy, roll back (section 9).

## 5. The API is slow (not drilled, but see the load test)

Alert `SlowRequests` (95th percentile over 2 seconds for 5 minutes, assistant excluded).

1. Dashboard: is the request rate high? `docs/load-test-week5.md` shows the service queuing at around 50 requests a second (one lock
   serialises scenario work), so a busy hour looks like this. Slowness with a low request rate is something else.
2. One huge scenario? Look for slow `POST /scenarios` lines (`duration_ms` in the log). Planning a big network is expensive by nature.
3. `docker stats --no-stream` for CPU and memory of each container. API memory over about 1 GiB with few users is worth an issue (I have not tested for leaks).
4. Restarting the API (`docker compose restart api`) clears queues; it loses nothing, but the in-memory rate-limit counters and login
   lockouts reset.

The assistant (`/agent/chat`) is slow on purpose-built grounds: it waits on a local language model, 7 to 16 seconds is normal on this laptop. It is excluded from the alert.

## 6. Restore from a backup

Backups: the `backup` container writes a `pg_dump` every 24 hours (`BACKUP_EVERY_HOURS`), keeps the newest 14 (`BACKUP_KEEP`), in the
`backups` volume, with a SHA-256 file next to each. List them: `docker compose exec backup ls -l /backups`.

Check that backups are restorable (drilled, run it routinely, for example weekly):

```bash
scripts/restore_verify.sh          # take a backup, restore it into a scratch database, compare every table, delete the scratch
```

It compares row counts and a content fingerprint per table with the live database. I also damaged a backup file on purpose and
the check failed on the checksum, so a silently corrupted backup is caught.

Restore a backup as the live database (drilled once, on test data):

```bash
scripts/restore_to_live.sh                         # newest backup; asks you to type "restore"
scripts/restore_to_live.sh copilot-<stamp>.dump    # a particular one
```

What I did: created a scenario, took a backup, created a second scenario, ran the script. Afterwards the first scenario was there and
the second was gone (that is what a restore means: everything after the backup is lost), the API was healthy, and the old database was
kept under a new name until I dropped it by hand. The script stops the API first and starts it afterwards. It was drilled on a database
of a few hundred kilobytes: I do not know how long a big one takes.

If the whole database volume is lost (not drilled): `docker compose up -d db`, create the empty database as the script does, restore
into it with `pg_restore --no-owner -d copilot /backups/<file>`, then start the rest. The `backups` volume is a different volume from
`pgdata`, but see the limits below.

Limits that matter: the backups sit on the same machine as the database. A disk failure, a deleted Docker volume set or a stolen
laptop takes both. Copy them somewhere else (`docker cp`, or a bind-mount to another drive); this project does not do it for you. They
contain password hashes and webhook secrets, so protect the copy like the database itself.

## 7. Disk full (not drilled)

Postgres stops accepting writes (section 1 symptoms) and containers may fail to start.

1. `docker system df` shows what Docker uses. Logs are capped at 3 files of 10 MB per container, so they are rarely the cause.
2. Prometheus keeps 15 days (`--storage.tsdb.retention.time=15d`); shorten it if it grows too much.
3. The Grafana image is 1.89 GB; unused images: `docker image prune` (it asks first).
4. Never delete the `pgdata` volume to make space.

## 8. Someone is guessing passwords, or a user is locked out (not drilled)

- A user who typed a wrong password five times in five minutes is locked for five minutes. They only have to wait. Lockouts are in
  memory, so `docker compose restart api` clears them (and everyone else's).
- Alert `LoginFailuresSpike`, or many `login_failed` or `login_blocked` rows in `GET /security-events`, means someone is trying
  passwords. Look at the `client` field in the logs. The per-address limit (10 logins a minute) slows one source down; it does not stop
  a distributed attempt. Remember that behind a proxy every user shows up as the proxy's address.
- Disable a user at once: `docker compose exec api python scripts/create_user.py disable <name>` (also `enable`, `role`, `list`; only `list` was run on this stack, the rest are covered by the tests). Use `exec -it` when a command asks for a password. The role is read from the database on every request, so the effect is immediate and an already-issued token stops working.

## 9. Deploy and roll back (not drilled)

Deploy: `git pull`, then `scripts/up.sh`. It rebuilds the image, runs `migrate` (Alembic) before the API starts, and smoke-tests the result.
Take a backup first (`docker compose exec backup /scripts/backup.sh`).

Roll back: check out the previous commit and run `scripts/up.sh` again. Code rolls back; a database migration does not by itself. The two migrations have a `downgrade` function each, but I have never run them against data, so do not rely on them. If a deploy included a migration that must be undone, restore the pre-deploy backup (section 6).

## 10. Rotating secrets (not drilled)

| Secret | Where | Effect of changing |
|---|---|---|
| `COPILOT_JWT_SECRET` | `.env` | everyone is logged out (tokens stop verifying); users log in again |
| `ERP_API_KEY` | `.env` (and the real ERP) | change it in both places, then `docker compose up -d erp api` |
| `METRICS_TOKEN` | `.env` and `.secrets/metrics_token` (Prometheus reads the file) | the file and `.env` must match, then `docker compose up -d api erp prometheus` |
| `GRAFANA_ADMIN_PASSWORD` | `.env` | only applies to a fresh Grafana volume; for a running one change it in Grafana |
| `COPILOT_PG_PASSWORD` | `.env` AND inside Postgres | changing `.env` alone breaks the API (section 3); also run `ALTER USER copilot PASSWORD '...'` in the database first |
| a user's password | `scripts/create_user.py` | immediate |
| webhook secrets | `DELETE` and re-create the webhook | the receiver must be given the new secret |

A secret that was ever committed, pasted in a chat, or left in a log must be treated as leaked and replaced.

## 11. Things nobody has handled yet

- Alerts go nowhere (no Alertmanager, no email or chat hook).
- No off-machine backup copy, no encryption of backups at rest.
- No HTTPS: put a reverse proxy in front before this faces anything but a laptop.
- GitHub Actions workflow exists but has never run (the project has no remote yet).
- No upgrade plan for Postgres 16 or for the base images beyond rebuilding.
