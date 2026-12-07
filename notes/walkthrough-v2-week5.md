# Walkthrough: Version 2, week 5 (running it like a real service)

Read in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes. Numbers: `docs/load-test-week5.md`. Procedures: `docs/runbook.md`.

## What was there before
Everything ran from a terminal with `scripts/dev_up.sh`, on my machine's Python, with no record of what a running instance was doing and no way to rebuild it from nothing.
"It works on my laptop" was the whole deployment story.

## 1. A container is a recipe plus a sealed box
`Dockerfile` describes how to build an image: start from a small Python image, install pinned dependencies (`requirements-api.txt`), copy the code, run as a non-root user.
`docker-compose.yml` says which boxes run together and how they find each other (by service name: the API reaches the database at `db:5432`).
Hardening you can point at: read-only filesystem, all Linux capabilities dropped, no-new-privileges, the database has no published port, every published port is bound to 127.0.0.1.
Why pin versions: the same recipe must give the same system next month.

## 2. Secrets
`scripts/up.sh` writes `.env` with random secrets (owner-only, in `.gitignore`) the first time. Nothing secret is in an image or in a file that is committed.
A secret that has ever been committed must be treated as leaked, even if the commit is deleted later.

## 3. Logs and metrics answer different questions
Logs: what happened to this request? One JSON line per request with `request_id`, route, status, duration, user. The same id is on every other line written while handling it and is returned in the `x-request-id` header.
Metrics: how is the service doing overall? Counters and histograms scraped by Prometheus from `/metrics`.
What is never logged: bodies, passwords, tokens. What is never a metric label: the real path. Labels use the route template (`/scenarios/{scenario_id}`), because one scanner trying a million URLs must not create a million time series.
Code: `src/copilot/observability.py`, tests in `tests/test_observability.py`.

## 4. Health checks
`/health` returns 503 when the database cannot be reached. A health check that always says "ok" is worse than none: Docker's `healthcheck` and the start-up order (`depends_on: service_healthy`) rely on it telling the truth.

## 5. The dashboard and the alerts
`scripts/build_dashboard.py` generates the Grafana JSON, so the panels are reviewed as code. Alert rules are in `ops/prometheus/alerts.yml`. There is no Alertmanager, so nothing is sent anywhere. That is a stated limit, not an oversight I want you to hide.
I checked that every panel's query returns a valid answer from Prometheus (some are legitimately empty: no webhooks, no assistant questions). I did not get to look at the rendered dashboard in the browser, so look at it yourself at http://127.0.0.1:3030.

## 6. Backups you have never restored are a hope
`scripts/backup.sh` (pg_dump, written under a temporary name then renamed, SHA-256 next to it, old ones pruned). `scripts/restore_verify.sh` restores into a scratch database and compares row counts and a content fingerprint for every table. I also corrupted a copy on purpose to see the check fail.
`scripts/restore_to_live.sh` does the real thing: stop the API, restore into a new database, rename the old one aside (kept), rename the new one into place, start the API. I drilled it once with two marker scenarios, one made before the backup and one after: only the first survived.
That is the cost of any restore: everything since the backup is gone.

## 7. The load test
Locust, simulated people who log in and then mostly read. Median 15 ms up to 10 users; the tail grows by 25; the median moves at 50; throughput levels off near 48 requests a second.
The likely cause is the single lock around scenario work, but I did not profile it. The generator shared the laptop with the containers.
The default rate limits cut a 10-user test off: ten people behind one address would hit the login limit. Knowing that is part of the result.

## 8. The runbook
Each procedure says whether I drilled it. Four were: database down, ERP down, restore, corrupted backup. The rest were written from reading the code. A runbook full of untested steps looks the same as one full of tested steps, so the labels matter.

## 9. A bug the test suite found in my own setup
When the whole suite ran, one logging test failed, but it passed alone. Cause: the database tests run Alembic, whose `fileConfig` call switches off every logger that already exists (a default). In a real process that would have silenced the request log after a migration ran. Fixed with `disable_existing_loggers=False` in `migrations/env.py`.
The lesson: a test that passes alone and fails in the full run is telling you about shared state.

## Self-test questions
1. Why does the metrics label use `/scenarios/{scenario_id}` and not the real URL?
2. What is the difference between a log line and a metric? Give one question each answers best.
3. Why must `/health` return 503 when the database is down, rather than 200 with a message?
4. What is the point of `read_only: true`, `cap_drop: ALL` and a non-root user, and what attack does each narrow?
5. Why does the backup script write to a `.partial` name and rename?
6. What does `restore_verify.sh` check, and why is "pg_restore did not complain" not enough?
7. In `restore_to_live.sh`, why is the old database renamed instead of dropped? What would you lose by restoring?
8. Read the load-test table. Where is the knee, and what two things would you do next to find out why?
9. Why did the 10-user run with default limits fail on login, and why does that matter if the company puts a proxy in front?
10. The alerts exist but nothing sends them. What exactly is missing, and who would notice an outage tonight?
11. Which runbook procedures were drilled and which were not? Why does the label matter?
12. Explain, in your own words, why a test can pass alone and fail in the full suite, using the Alembic example.
