# Incident response: a disruption arrives, the system investigates, a person decides

Version 3 follow-on, 7 Dec 2026. Code: `src/copilot/response/` (`solver.py`, `incidents.py`), the routes under `/incidents` in `src/copilot/api/app.py`, the assistant tool `find_best_response` in `src/copilot/agent/tools.py`. Measured results: `docs/incident-response-eval.md`. Everything runs on the generated network (seed 42); costs are made-up units.

## What problem this solves

Before, a planner had to hear about a disruption, open the app, ask the right questions and compare fixes by hand. Now a notice ("Chennai is closed for 20 days") can be sent to the API by a person, a feed or a script. The system then does what a planner would do first, on its own, and leaves a decision memo for an approver. It never changes the real plan itself.

## What happens, step by step

1. `POST /incidents` (planner role) records the notice and returns at once (HTTP 202). The port must be one a supplier ships through (otherwise 422 with the list of known ports).
2. In the background, the investigation (`incidents.investigate`):
   - creates a what-if scenario that applies the closure to the baseline and reads how many orders it makes late and which raw materials are behind them;
   - if no order gets later, the incident ends as `no_action_needed`;
   - otherwise runs the response search (below) for the cheapest set of fixes that keeps the on-time rate at a target (default: one point below the normal plan; a person can pass another target and a cost cap);
   - saves the best response as a second scenario that branches off the first;
   - writes the decision memo: the situation, the impact, the main causes, the recommended fixes with late orders, on-time rate and extra cost, a short table of cheaper and dearer alternatives, how it compares with the engine's two ready-made fixes, what approving will do, and the assumptions.
3. The incident waits as `awaiting_approval`. Only a user with the approver role can `POST /incidents/{id}/approve` (the response becomes the new baseline, signed with the logged-in user's name, and webhooks fire as for any commit) or `/reject`. A planner can ask for the investigation again (`/reinvestigate`).
4. `GET /incidents/{id}/memo` returns the memo as markdown for an email or a ticket.
5. The same flow is a web page, `/ui/incidents.html` (linked from the main page): report a disruption, watch it investigate (the page refreshes every 3 seconds while one is running), read the memo as tables, and, for an approver, approve or reject with a confirmation and an optional note. Planners see the memo but no decision buttons. All server text is put on the page as plain text, and the page loads no inline script or style (the content policy forbids them).

Statuses: `received`, `investigating`, `awaiting_approval`, `no_action_needed`, `no_response_found`, `approved`, `rejected`, `failed`.

## The response search (`solver.py`)

Options are per raw material: air-freight it (5-day lead time, a premium) or buy it from the fastest unaffected supplier (the engine's own alternate-supplier rule), one or neither. Every option and every combination is evaluated by re-planning the whole order book with the real engine (about 0.35 s each); nothing is estimated.

The search is greedy:
1. plan with each option alone and keep those that cut late days;
2. rank them by late days saved per unit of cost;
3. add them one at a time, keeping an addition only if late days fall, one option per material; the path from "do nothing" to "everything that helped" is a cost-against-late-orders frontier. Because the cheaper kind of fix usually ranks first for a material, this walk rarely chooses air freight, which saves more orders at a higher price; a second walk with air freight only covers that end of the range, and the two are merged. (The first evaluation showed the need: without the second walk the search could not reach the service level of the air-freight preset in 8 of 30 comparisons.)
4. pick the cheapest point on it that meets the target (or, if none does, the one with the fewest late orders within the cost cap);
5. refine: drop any option whose removal does not add late orders, then swap an air-freight for the supplier switch of the same material where that is cheaper and no worse.

It uses at most 80 plans, 3 to 40 seconds on this machine (median 11 s over the 15 cases of the evaluation where a closure makes orders late). It is not an exact optimiser. It can miss combinations whose parts only help together, and it never tries an option that helps nothing alone. `docs/incident-response-eval.md` measures how far it is from trying everything on small cases.

## Where the language model is, and is not

The investigation is code, so the same notice gives the same options. A language model is optional (`COPILOT_INCIDENT_NARRATION=1`, or `incident_llm=` when creating the app) and only writes the short summary at the top of the memo. It is shown the memo's numbers, never the free-text note on the incident, and its answer is kept only if every number and id in it appears in those facts, it is under 900 characters and it does not claim that anything was approved or done. Otherwise a fixed template is used and the memo says which one it used (`summary_source`). The default is the template: deterministic and offline.

The assistant has a second way in: the tool `find_best_response`. Asked for "the cheapest response that keeps us at 96% on time", it calls the same search on a disruption it simulated and creates a child scenario. A target or cost cap passed to the tool must be a number the planner wrote (`check_response_request`). It runs under the app's global lock, so other requests wait for that long; the `/incidents` route is the non-blocking way.

## What keeps it safe

- Nothing changes the baseline until an approver says so. Tests check the baseline's plan before and after an investigation, and after a rejection.
- The approver is the logged-in user, never a name in the request (a body that names one is refused).
- If the baseline changed between the memo and the approval (somebody else committed, or the ERP data was refreshed), the approval is refused with 409 `stale_incident`; re-investigate first. The same check fails an investigation whose baseline moved while the search ran.
- The search runs without the store lock, so other requests are served while it works (tested: reads answer in a fraction of a second while a search runs; a search holding the lock would block them).
- Only one investigation runs at a time; a fourth incident reported while three are being investigated is refused (429). An incident left `investigating` by a restart is marked `failed`.
- Incidents, memos and decisions are saved (table `incidents`, migration 0003) and every step is in the audit log (`incident_received`, `incident_memo_ready`, `incident_approved`, `incident_rejected`).

## Limits, stated plainly

- Only port closures. A strike, a quality hold or a demand spike would need new investigations.
- Two fix types, 5-day air freight and one alternate supplier. No partial quantities, no splitting a purchase order, no capacity limits on the alternate supplier.
- The search is greedy, takes 3 to 40 seconds, and its answer is compared with exhaustive search only on 5 materials.
- The network, lead times, premiums and the target rule (normal on-time minus one point) are assumptions. Costs are in made-up units.
- The notice comes from a person or a script. There is no real news feed; reading one is a separate piece of work with its own risks (a false notice).
- Approving makes the disruption itself part of the baseline plan too (the response branches off it). That is intended: once a port is closed, the plan should know. It is also why approval is a person's decision.
