# Supply Chain Disruption Copilot: build checklist

Tick a box only when the item works and you can explain it out loud without notes.
Rule: if you can't explain it, it isn't done.

Working mode: tutor mode. Claude explains each piece, you type the code, Claude reviews.
Interview date: ____ (fill in; if it is under 2 weeks away, finish Phase 0 and Version 1 steps 1-5 first)

Status (7 Dec 2026): code for V1 steps 1 to 8, V2 weeks 1 (except Olist, which needs your own Kaggle download), 2, 3, 4 and 5 is written and tested (586 tests pass, 5 skipped; week 5 stack, logs, metrics, backups, load test and runbook: docs/runbook.md, docs/load-test-week5.md; week 4 roles and abuse tests in tests/test_security.py, scans in scripts/security_scan.sh, see docs/security-week4.md; agent eval, 83 cases: qwen3:8b 83% on the first run and 90% after fixes, qwen3:14b 78% and 86%, see docs/agent-reliability-week3.md). The boxes below stay
unticked until you can explain each item out loud. Read notes/walkthrough-steps-1-2.md and notes/walkthrough-step-3.md and notes/walkthrough-step-4.md and notes/walkthrough-step-5.md and notes/walkthrough-step-6.md first.

---

## Phase 0: API foundations (about 3 days)

Do these exercises in ~/Downloads/copilot-learning/phase0, not in this project folder.

Learn: HTTP methods, status codes, headers, JSON, how a request travels from client to database and back.
Use: curl, Python `requests`, FastAPI, pytest.

- [ ] Call a free public API with `curl`; note the URL, method, headers, body and status code
- [ ] Call the same API with Python `requests`
- [ ] Trigger a 200, 201, 400, 401, 404 and 500 on purpose and write down what each means
- [ ] Build a tiny FastAPI inventory API with create, read, update, delete
- [ ] Open `/docs` and use it to call your own endpoints
- [ ] Draw the request path (client > HTTP > route > function > database > response) from memory
- [ ] Write pytest tests for each endpoint, including bad input
- [ ] Explain, out loud, the difference between GET and POST and between 400 and 500

Done when: you can build a small CRUD API without copying and explain every line.

---

## Version 1: the working Copilot (about 3 weeks)

Build strictly in this order. Each step must be demoable before you start the next.

### Step 1: Data generator
- [ ] Plants, distribution centres, 200 SKUs
- [ ] Bill of materials (BOM) and lead times
- [ ] Seasonal demand with noise
- [ ] Fixed random seed so results repeat
- [ ] Explain: why does the data need to be realistic?

### Step 2: Planning engine (the core; about 300 lines)
- [ ] Demand netting against inventory
- [ ] BOM explosion with lead-time offsetting
- [ ] Safety stock and reorder points
- [ ] Unit tests with hand-calculated expected values
- [ ] Explain: netting, BOM explosion, safety stock, reorder point

### Step 3: Forecasting
- [ ] Naive baseline
- [ ] Holt-Winters (or exponential smoothing)
- [ ] WAPE scored on held-out time-ordered data
- [ ] Record the real numbers, even if they are bad

### Step 4: Scenario branching
- [ ] Scenario stores only a diff on top of the baseline
- [ ] Create, run and compare scenarios side by side
- [ ] Baseline is never modified by a scenario
- [ ] Explain: why a diff and not a full copy?

### Step 5: API
- [ ] FastAPI endpoints for scenarios, plans, shortfalls
- [ ] SQLite or DuckDB storage
- [ ] Mock ERP service (separate small API) that holds orders and inventory
- [ ] The Copilot pulls data from the mock ERP over HTTP
- [ ] API-key authentication
- [ ] Pagination and filtering (`/orders?status=late&page=2`)
- [ ] Consistent error format
- [ ] Webhook fired when a scenario is approved
- [ ] OpenAPI spec exported and a short integration guide written

Milestone: Steps 1-5 working = a strong, demoable project even without the agent.

### Step 6: Agent layer
- [ ] Tools: `get_shortfalls`, `create_scenario`, `expedite_order`, `compare_scenarios`
- [ ] Local model via Ollama (7-8B)
- [ ] Guardrail: agent can only write inside a scenario
- [ ] Guardrail: committing to baseline needs human approval
- [ ] Decision: which parts are fixed workflow and which are agent choices (Anthropic Academy agents section helps here)

### Step 7: Eval harness
- [ ] 20 scripted disruptions with expected outcomes
- [ ] Score tool choice and final answer
- [ ] Log every failure with the reason
- [ ] Record the pass rate honestly

### Step 8: Thin UI
- [ ] Chat box
- [ ] KPI table (baseline vs each option)
- [ ] Scenario switcher

### Customer-facing layer (`docs/`)
- [ ] Mock discovery call script and notes for a fictional planner
- [ ] One-page scoping brief
- [ ] 8 user stories with acceptance criteria
- [ ] 3-minute demo video

### Version 1 finish line
- [ ] Demo works: "Chennai port is closed for 10 days" end to end
- [ ] README explains what it is, how to run it, and what is synthetic
- [ ] You can explain every file without notes

---

## Version 2: real data and production-grade engineering (5 weeks)

Do this after Version 1. If time is short, finish weeks 1-3 first.

### Week 1: real data and a real database
Learn: data cleaning, Parquet, DuckDB, relational design, migrations.
Use: pandas, DuckDB, Pandera, PostgreSQL (Docker), SQLAlchemy, Alembic.
- [ ] Download M5 Forecasting and Olist; check each licence and note it in the README
- [ ] Convert raw files to Parquet and explore in DuckDB
- [ ] Cleaning step that logs everything it fixes
- [ ] Map real demand onto the existing structure (BOMs and supplier lead times stay synthetic)
- [ ] Move from SQLite to PostgreSQL with migrations
- [ ] Write `DATA.md`: which fields are real, which are synthetic
- [ ] Done when: engine runs on tens of thousands of real series and a data quality report is generated automatically

### Week 2: deeper planning logic and forecasting at scale
Learn: capacity constraints, multi-sourcing, working-day calendars, basic linear programming, proper backtesting.
Use: PuLP or OR-Tools, statsforecast or statsmodels, pytest, Hypothesis.
- [ ] Working-day calendars and holidays in lead times
- [ ] Plant capacity limits; flag overload and propose shifting production earlier
- [ ] Second supplier for some parts, with an order-splitting rule
- [ ] Forecast thousands of series; report WAPE vs naive baseline by product group
- [ ] Tests for every rule, including zero demand and no supplier
- [ ] Done when: engine respects capacity and calendars and you can state forecast error vs baseline

### Week 3: making the agent reliable
Learn: why small models fail at tool calling, structured outputs, designing evaluations.
Use: Ollama, Pydantic, pytest.
- [ ] Strict Pydantic schema for every tool; reject invalid calls with a retryable error
- [ ] Ollama structured output to force valid JSON
- [ ] Every answer cites the tool result it came from
- [ ] All maths stays in the engine; the model only chooses tools and explains
- [ ] Grow evals from 20 to about 80 cases, including vague, impossible and adversarial requests
- [ ] Run the same evals on 2-3 local models; record pass rate, failure types, speed
- [ ] Done when: you have a published pass rate with a failure breakdown, and nothing can change the baseline without approval

### Week 4: security and API hardening
Learn: authentication vs authorisation, OWASP API Security Top 10, rate limiting, secrets, input validation.
Use: FastAPI security tools, PyJWT, passlib, slowapi, pip-audit, Bandit.
- [ ] Login with roles: viewer, planner, approver (only approvers commit)
- [ ] Audit log: who changed what, when
- [ ] Rate limiting and request size limits
- [ ] Secrets in environment variables; none committed to Git
- [ ] Dependency and code scans
- [ ] Abuse tests: wrong role, expired token, oversized input, injection-style strings
- [ ] Done when: every role is tested for what it can and cannot do

### Week 5: running it like a real service
Learn: containers, continuous integration, logs vs metrics, backup and restore, load testing.
Use: Docker and Compose, GitHub Actions, structlog, prometheus-client, Prometheus, Grafana, pg_dump, Locust.
- [ ] Containerise API, database and mock ERP; run with Docker Compose
- [ ] GitHub Actions runs tests and evals on every push
- [ ] Structured logging, `/health` endpoint, metrics (requests, latency, errors)
- [ ] Small Grafana dashboard
- [ ] Scheduled database backup, then restore into a fresh database and verify
- [ ] Load test; record where it slows down
- [ ] Runbook ("what to do when the database is down")
- [ ] `LIMITATIONS.md` stating honestly what is not production-proven
- [ ] Done when: someone can clone the repo, run one command, and get everything up with tests passing

### Week 6 (extension): a second real dataset, delivery times (Olist)
Learn: cleaning timestamps, scoring a forecast on orders it has not seen, avoiding look-ahead, reporting a result that does not favour your method.
Use: DuckDB, pandas, the planning engine.
- [ ] Explain what was excluded from Olist and why (`docs/olist-data-quality-report.md`)
- [ ] Explain what "delivered orders only" does to every on-time figure
- [ ] Explain the no-look-ahead rule for the rolling promise and the test that checks it
- [ ] Explain why the promise comparison has no winner, and why saying so is the result
- [ ] Explain what is real and what is synthetic in `docs/olist-shock-demo.md`
- [ ] Done when: you can say, in two sentences, what Olist added to the project and what it must not be used to claim

### Version 3: costs, a shared money limit, a learning agent, stock advice
Learn: cost models, inventory policies, fair baselines, reinforcement learning basics, testing a result against assumed numbers, giving an assistant a tool without letting it calculate.
Use: the cost simulator, PPO (stable-baselines3), the assistant's tool layer. Read `notes/walkthrough-v3.md`.
- [ ] Explain holding, ordering and lateness cost, and why batching was the biggest single saving
- [ ] Explain what beta means and why a tight budget leaves more for a clever method to win
- [ ] Explain why the tuned formulas, not the untuned ones, were the fair opponent
- [ ] Explain the failed first agent: why it collapsed and what fixed it, and that the test set had been looked at
- [ ] Explain why the agent "roughly ties", and what the two follow-up experiments do and do not show
- [ ] Explain what the sensitivity run showed depends on an assumption (the price of a late unit)
- [ ] Explain how the stock advice tool stops the model inventing a number or a limit, with the cut-by-30% example
- [ ] Done when: you can say, in two sentences, what V3 added and what it must not be used to claim

### Incident response: a notice arrives, the system investigates, a person decides
Learn: background work in an API, searching a space of fixes, checking a model's text against facts, approval gates and stale decisions.
Use: the planning engine, FastAPI background tasks, the assistant's tool layer. Read `docs/incident-response.md` and `notes/walkthrough-incidents.md`.
- [ ] Explain the flow from a notice to an approved response, and which steps use a language model
- [ ] Explain the greedy response search, its frontier and what it can miss
- [ ] Explain what `docs/incident-response-eval.md` measured (Part A and Part B) and what it does not show
- [ ] Explain why the search runs without the shared lock, and how that was tested
- [ ] Explain the stale-memo guard and why the approver's name comes from the login
- [ ] Explain how the model's summary is checked, and why the incident note never reaches the model
- [ ] Done when: you can say, in two sentences, what this added and what it must not be used to claim

---

## Honesty rules
- Only put on the resume what actually runs.
- Only quote numbers your own evals or backtests produced.
- Label synthetic data as synthetic.
- Use generic terms; don't use Kinaxis product names you can't explain.
- "Built to production standards" is fine. "Production-proven" is not, until real users have used it.
