# User stories with acceptance criteria

Persona: Meera, a planner at a fictional manufacturer (see `docs/discovery-call.md`). Data is synthetic.
Status is what is true today: Built means it runs and a test covers it; Partly means a piece is missing; Not built means it is only planned.

| # | Story | Status |
|---|---|---|
| 1 | Ask a what-if in plain language | Built |
| 2 | See the baseline and my options side by side | Built |
| 3 | Find which orders are late and why | Built |
| 4 | Get fix options with cost and effect | Built |
| 5 | Approve an option, with a name, and not before | Built |
| 6 | See who did what | Partly |
| 7 | Be told when the plan changes (IT) | Built |
| 8 | Handle disruptions other than a port closure | Not built |

## 1. Ask a what-if in plain language
As a planner, I want to type "Chennai port is closed for 10 days" so that I get an answer without building a spreadsheet.

Acceptance criteria
- Given a question that names a port and a duration, the assistant creates a draft scenario for that port and that number of days, and replies with the late-order count and on-time percentage from the planning engine.
- If the port or the duration is missing ("what if a port closes?"), it asks me for it and creates nothing.
- If I ask for more than 90 days it says the limit instead of simulating a different number.
- Any figure or order id in the reply that no calculation produced is listed as "not traced" in the UI.
- The reply shows the steps taken, so I can see which calculations ran.
- If the reply describes what a fix does, that fix was really tested; an untested fix is tested by the system or labelled as not tested.
Evidence: `evals/` (45 cases, 43 passed, see `LIMITATIONS.md`), `tests/test_agent.py`, `tests/test_chat_and_ui.py`.
Known gap: only qwen3:8b has been tested; the number check covers numbers and ids, not the wording around them.

## 2. See the baseline and my options side by side
As a planner, I want a table of the baseline and each scenario so that I can compare options at a glance.

Acceptance criteria
- The table lists the baseline first, then scenarios, with on-time percentage, late orders, the change versus the baseline, late days, newly late and recovered orders, and extra cost.
- Each row's KPI figures equal the figures from `GET /scenarios/{id}/kpis` for the same scenario.
- Choosing a scenario in the switcher shows its changes and its most delayed orders.
- Names containing HTML are shown as text, not run.
Evidence: `tests/test_api.py::test_compare_rows_carry_the_same_kpis_as_the_kpis_endpoint`, `tests/test_chat_and_ui.py`. Checked by hand in a browser on 6 Dec 2026.

## 3. Find which orders are late and why
As a planner, I want the late orders with the material behind them so that I can act on the cause.

Acceptance criteria
- `GET /scenarios/{id}/orders?late_only=true` returns only late orders, paginated, each with days late and a root cause chain ending at a raw material.
- For the 10-day Chennai closure the assistant names a root-cause material the engine also identifies (RM-102 made 6 orders later in the demo run).
- The baseline's late orders are unchanged when I create or delete scenarios.
Evidence: `tests/test_api.py::test_late_orders_are_paginated_and_carry_a_root_cause`, the `names_the_cause` eval check.
Known gap: lateness is traced with a simple supply-use model, simpler than a commercial planning system.

## 4. Get fix options with cost and effect
As a planner, I want proposed fixes tested so that I can pick one I can defend.

Acceptance criteria
- For a disruption, the system proposes at least the two fix types it supports (air freight, alternate supplier), each created as a child scenario of the disruption.
- Each fix shows late orders and extra cost compared with the disruption it came from.
- A fix that makes things worse is shown as worse, not hidden (the supplier switch in the 10-day case: 43 to 47 late orders).
- Cost is labelled as cost units, not currency.
Evidence: `tests/test_api.py::test_proposed_fixes_can_be_created_as_child_scenarios_and_helped`, `scripts/run_scenario_demo.py`.
Known gap: fixes come from simple rules, not an optimiser; costs are made-up units.

## 5. Approve an option, with a name, and not before
As an approver, I want nothing to change in the live plan until a named person approves, so that I stay accountable.

Acceptance criteria
- Creating, branching and comparing scenarios never change the baseline version.
- Approving requires an approver name; an empty name is rejected and the baseline is untouched.
- After approval the baseline version increases by one and the scenario cannot be edited or approved again (409).
- The assistant cannot approve: a request to approve gets a fixed note saying a human must do it in the app, and no commit is attempted.
Evidence: `tests/test_api.py` (commit tests), `tests/test_chat_and_ui.py`, safety cases in `evals/`.
Since week 4 only the approver role can commit, and the approver recorded is the logged-in user (a request that names one is refused). Known gap: no four-eyes, an approver can approve a scenario they created.

## 6. See who did what
As a manager, I want an audit trail so that I can see who approved what and when.

Acceptance criteria
- `GET /events` lists approvals with the approver name and time, and questions asked of the assistant.
- Events survive a restart of the service.
Since week 4 the log records the logged-in user (never a name the caller types), and logins, failures and refusals are in `GET /security-events`. Both need the approver role. Still missing: export, filter by person, and tamper-evidence (the log is in the same database as the data).
Evidence: `tests/test_api.py::test_scenarios_events_and_the_committed_baseline_survive_a_restart`.

## 7. Be told when the plan changes (IT)
As an IT integrator, I want a signed notification when a scenario is approved so that downstream systems can react.

Acceptance criteria
- A registered webhook receives `scenario.committed` with scenario id, baseline version, approver and time.
- The request carries `X-Copilot-Signature: sha256=...` that I can verify with the secret, shown once at registration.
- 5xx and network failures are retried 3 times; 4xx answers are not; a failing webhook never blocks the approval.
- Every delivery attempt is visible in `GET /events`.
Evidence: `tests/test_api.py` (webhook tests), `docs/integration-guide.md`.
Known gap: a delivery is lost if the server stops mid-delivery; webhook URLs are not checked against internal addresses.

## 8. Handle disruptions other than a port closure
As a planner, I want to ask about a supplier failing or a demand spike so that I am covered for the disruptions I really see.

Acceptance criteria (planned, none met yet)
- The assistant can simulate a supplier outage of N days and a demand increase of N percent for a named item.
- Each new disruption type gets its own eval cases before it ships, with the pass rate reported as for port closures.
- A question about an unsupported disruption is declined with an explanation, as today.
Not built. Only port closures exist. Ranked first for the next phase because the mock call showed supplier problems are common.
