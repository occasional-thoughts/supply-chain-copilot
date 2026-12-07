# Supply Chain Disruption Copilot

A planning engine written from scratch, with an AI agent on top that runs what-if scenarios for supply chain disruptions.

Status: Version 1 steps 1 to 8 built; Version 2 week 1 (real M5 demand, cleaning and data quality report, forecast evaluation on 24,119 series, PostgreSQL with migrations) and week 2 (working-day calendars, plant capacity with a build-earlier proposal, second supplier with order splitting, statsforecast evaluation on real series) and week 3 (cited answers, guards against false claims, 83 eval cases on two models) and week 4 (logins with three roles, rate and size limits, webhook address checks, audit log, scans) built; see DATA.md. Version 1 detail: steps 1 to 8 built (data generator, planning engine, forecasting, scenario branching, API with mock ERP, agent, eval harness, web UI; 563 tests). Agent eval, 83 cases: qwen3:8b 90% and qwen3:14b 86% after the week 3 fixes (83% and 78% on the first run); see `docs/agent-reliability-week3.md` and LIMITATIONS.md. See [CHECKLIST.md](CHECKLIST.md) for the plan.

## The demo this is working toward

Type "Chennai port is closed for 10 days". The agent:
1. Creates a scenario branch off the baseline plan.
2. Re-runs the plan and lists which customer orders now miss their dates.
3. Proposes fixes (expedite, reroute, supplier swap) with cost and service impact.
4. Shows a baseline vs options KPI table.
5. Waits for human approval. Nothing touches the baseline until approved.

## Layout

- `CHECKLIST.md`: phases, steps and done-criteria
- Practice exercises live in ~/Downloads/copilot-learning, not here
- `docs/`: customer-facing material (integration guide, OpenAPI specs, discovery call script and notes, scoping brief, 8 user stories, demo video script; the video itself is yours to record)
- `notes/`: your own learning notes (write what you understood in your own words)
- `DATA.md`: which data is real and which is synthetic, with sources and licences
- `LIMITATIONS.md`: what is not production-proven

## Data

The default dataset is synthetic. Version 2, week 1 added real demand data (M5, Walmart unit sales) as an opt-in: see [DATA.md](DATA.md) for what is real, what is synthetic, the sources and the licences. The real data is not in this repository (licence), and is used for learning and a non-commercial portfolio only.

## How to run

The whole system in containers, with one command (needs only Docker with Compose; first run downloads and builds several GB of images, the largest being Grafana at 1.89 GB):

```
scripts/up.sh          # makes .env with random secrets, builds, starts everything, creates demo users, smoke-tests it
scripts/up.sh --test   # the same, and also runs the whole test suite in a container
scripts/up.sh --down   # stop (data stays)
```

Then: the web page and API http://127.0.0.1:8000/ (docs at /docs), Prometheus http://127.0.0.1:9090, Grafana http://127.0.0.1:3030 (user `admin`, password `GRAFANA_ADMIN_PASSWORD` in `.env`). Everything is bound to 127.0.0.1.
Demo passwords and the other secrets are in `.env` (owner-only, never committed). What to do when something breaks: `docs/runbook.md`.

Without containers, from source:

```
.venv/bin/python scripts/run_baseline.py   # generate data, plan, print KPIs
.venv/bin/python -m pytest -q                # run the tests
```

```
.venv/bin/python scripts/run_forecast_eval.py   # score the forecasting methods
```

```
.venv/bin/python scripts/run_scenario_demo.py   # Chennai port closure demo
```

Ask the agent a question (needs Ollama running; uses the installed qwen3:8b):

```
.venv/bin/python scripts/run_agent_demo.py "What if the Chennai port closes for 20 days?"
```

Run everything and open the web UI (starts the mock ERP and the Copilot API; Ctrl-C stops both):

```
scripts/dev_up.sh
```

The first run creates `.env.local` (random secrets, never committed) and three demo users: `demo-viewer`, `demo-planner`, `demo-approver`. Their passwords are in that file
(`grep PASSWORD_DEMO_APPROVER .env.local`). Open http://127.0.0.1:8000/ and log in. The UI has a scenario
switcher, a baseline-vs-scenarios table, the most delayed orders for the selected scenario, a box to ask the
assistant (needs Ollama running; first answers can take up to a minute), and an "Approve this scenario" button
that is shown to approvers only and records your login name. The API documentation is at http://127.0.0.1:8000/docs.

To start the two services by hand instead:

```
set -a; source .env.local; set +a          # secrets created by scripts/dev_bootstrap.py (run it once if the file is missing)
.venv/bin/uvicorn mock_erp.app:app --port 8100
ERP_BASE_URL=http://127.0.0.1:8100 .venv/bin/uvicorn copilot.api.app:app --port 8000   # in a second terminal, same environment
```

Read the notes/walkthrough-*.md files to understand the code.

## Real data and PostgreSQL (Version 2, week 1)

Real demand (needs the M5 files in the data folder, see DATA.md):

```
scripts/m5_run_all.sh                        # Parquet, cleaning, data quality report, forecast evaluation, demo
```

PostgreSQL for scenarios, audit log and webhooks (own container on port 5434, nothing else touched):

```
docker compose -f docker-compose.dev-db.yml up -d
COPILOT_DATABASE_URL=postgresql+psycopg://copilot:copilot_dev@127.0.0.1:5434/copilot .venv/bin/alembic upgrade head
COPILOT_DATABASE_URL=postgresql+psycopg://copilot:copilot_dev@127.0.0.1:5434/copilot scripts/dev_up.sh
scripts/test_on_postgres.sh                  # the API and database tests on PostgreSQL
```

Without `COPILOT_DATABASE_URL` the API uses a SQLite file as before. `copilot_dev` is a development password for a database bound to 127.0.0.1; change it with `COPILOT_PG_PASSWORD`.

## Calendars, capacity, second suppliers and forecasting at scale (Version 2, week 2)

All opt-in; the defaults reproduce version 1 exactly. The new fields are `Item.lead_time_unit`, `Item.resource_id` / `hours_per_unit`, `Item.alternate_supplier_id` (with `split_share`, `split_min_qty`), `Dataset.calendar` and `Dataset.resources`.

```
.venv/bin/python scripts/run_week2_demo.py            # synthetic demo of all three features -> docs/v2-week2-results.md
.venv/bin/python scripts/m5_statsforecast_eval.py     # library methods on the real M5 series (about 3 minutes) -> docs/m5-statsforecast-eval.md
```

Results: `docs/v2-week2-results.md` (synthetic, invented calendar, capacity and alternate suppliers) and `docs/m5-statsforecast-eval.md` (real demand). Limits: LIMITATIONS.md, last section.

## Agent reliability (Version 2, week 3)

```
.venv/bin/python scripts/run_evals.py --model qwen3:8b --out evals/results/mine     # all 83 cases (Ollama running)
.venv/bin/python scripts/run_evals.py --model qwen3:14b --cases week3               # only the 38 week 3 cases
.venv/bin/python scripts/week3_report.py                                            # rebuild docs/agent-reliability-week3.md from saved runs
```

Every chat answer now has `sources` and `figures` (where each number and id came from); the web page shows them under the answer. Results and every failure: `docs/agent-reliability-week3.md`. Limits: LIMITATIONS.md, last section.


## Security (Version 2, week 4)

```
scripts/security_scan.sh                                  # pip-audit and bandit; exit code 0 only if clean
.venv/bin/python scripts/create_user.py add maya planner  # users are made by whoever runs the server (asks for the password)
.venv/bin/python -m pytest tests/test_security.py -q      # 144 role and abuse tests
```

Three roles: viewer reads, planner creates scenarios and asks the assistant, approver commits and manages webhooks and audit logs. Log in at `POST /auth/login`, send the token as
`Authorization: Bearer <token>`. The approver on a commit is the logged-in user. What is protected, what the scans found, and what is not done: `docs/security-week4.md` and LIMITATIONS.md, last section.
Environment variables are listed in `.env.example`; secrets come from the environment only.

## Running it like a service (Version 2, week 5)

```
scripts/up.sh                       # everything, one command (see How to run)
scripts/smoke.py                    # 17 checks against the running system (up.sh runs it)
scripts/restore_verify.sh           # backup, restore into a scratch database, compare every table
scripts/restore_to_live.sh          # put a backup back as the live database (asks you to type "restore")
loadtest/run.sh                     # step 1 to 100 simulated users, results in loadtest/results/
.venv/bin/python scripts/build_dashboard.py   # regenerate the Grafana dashboard file
```

Built: containers (non-root, read-only filesystem, no extra privileges) for API, mock ERP, database, Prometheus, Grafana and a daily backup job; JSON logs with a request id on every
line; Prometheus metrics at a token-protected `/metrics`; a `/health` that checks the database; a provisioned Grafana dashboard; alert rules; backups with checksums and a verified restore;
a load test; a GitHub Actions workflow; `docs/runbook.md`; `docs/load-test-week5.md`. What is not proven: LIMITATIONS.md, last section.

## Real delivery times (Version 2, week 6)

Needs the Olist files in the data folder (see DATA.md; unpacked from the Kaggle zip).

```
scripts/olist_run_all.sh                 # Parquet, cleaning and quality report, delivery analysis, slowdown demo
.venv/bin/python -m pytest tests/test_olist.py -q
COPILOT_REAL_DATA_TESTS=1 .venv/bin/python -m pytest tests/test_olist.py -q   # also checks the published numbers against the real files
```

Reports (aggregate numbers only): `docs/olist-data-quality-report.md`, `docs/olist-delivery-analysis.md` (slow periods, how well delivery-date promises hold up on unseen orders), `docs/olist-shock-demo.md` (a real-sized slowdown applied to the synthetic supply chain). What it does not show: LIMITATIONS.md, last section.

## Cost-based ordering (Version 3, phase 1)

```
.venv/bin/python scripts/inventory_baselines.py        # 300 items, about 15 seconds; writes docs/inventory-baselines.md
.venv/bin/python -m pytest tests/test_inventory.py -q
```

A day-by-day simulator with holding, ordering and lateness costs, driven by real demand (M5) and real delivery-time spread (Olist); four ordering policies compared on weeks they were not tuned on. See `docs/inventory-baselines.md` and LIMITATIONS.md, last section.

## Many items, one budget, and a learning agent (Version 3, phase 2)

```
.venv/bin/python scripts/inventory_budget_train.py 1 1500000   # seeds 1 to 3, about 5 minutes each
.venv/bin/python scripts/inventory_budget_eval.py              # writes docs/inventory-budget.md
.venv/bin/python -m pytest tests/test_inventory_budget.py -q
```

Ten items share a limit on money tied up in stock (on the shelf plus on order). Simple formulas, tuned formulas and a PPO agent (3 training runs) are compared on 40 unseen portfolios. Result: the agent gets close to the tuned formulas but does not beat them. See `docs/inventory-budget.md` (including the failed first training run) and LIMITATIONS.md, last section.

## Stock advice in the assistant (Version 3)

The assistant can answer "money for stock is capped at 70% and deliveries are 14 days late for 4 weeks, what should we order?" with the tuned ordering policy and an honest trade-off. Run it with `.venv/bin/python scripts/run_agent_demo.py --stock "..."`. See `docs/stock-advisor.md`; tests are `tests/test_stock_advisor.py`.

Sensitivity to the assumed cost rates: `.venv/bin/python scripts/inventory_sensitivity.py` (about 13 minutes) writes `docs/inventory-sensitivity.md`.

## Incident response (Version 3 follow-on; 7 Dec 2026; `docs/incident-response.md`)

A disruption notice (`POST /incidents`, planner role) now starts work on its own: the system builds the closure scenario, measures the damage, searches for the cheapest combination of fixes that keeps the on-time rate at a target, saves the best as a second scenario and writes a decision memo. The incident then waits as `awaiting_approval`; only an approver can approve it (the response becomes the baseline, signed with the logged-in user's name, webhooks fire) or reject it. A memo written for an older baseline cannot be approved (409). The assistant gets the same search as a tool, `find_best_response`.

- Code: `src/copilot/response/` (`solver.py` the search, `incidents.py` the flow), routes under `/incidents` in `src/copilot/api/app.py`, table `incidents` (migration 0003). Demo: `scripts/send_incident.py Chennai 20` against a running `scripts/dev_up.sh`.
- Measured: `docs/incident-response-eval.md` (`scripts/response_eval.py`): every port closed 10, 20 and 30 days against the engine's two ready-made fixes, and the greedy search against trying every combination on small cases.
- The language model is optional and only writes the short summary at the top of the memo; the summary is kept only if every number in it is in the memo's facts, otherwise a template is used.
- Web page: `/ui/incidents.html` (report, watch, read the memo, approve or reject). Checked in a browser on a scratch database: planner reports, memo appears, planner sees no decision buttons, approver approves, baseline goes to version 2.
- Walkthrough with 15 self-test questions: `notes/walkthrough-incidents.md`.
