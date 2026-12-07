# Scoping brief: Supply Chain Disruption Copilot

For: Acme Manufacturing (fictional customer, built from the mock call in `docs/discovery-call.md`)
Status: proposal for a pilot. Everything measured so far is on synthetic data.

## The problem

When a disruption hits (a port closes, a supplier is late), a planner spends hours in spreadsheets finding which
customer orders are at risk and why, then compares fixes from memory. Decisions are slower and less defensible than they need to be.

## What we propose

A copilot that sits next to the ERP, reads it read-only, and answers "what if" questions by re-planning on a
copy of the plan. A planner types a question such as "Chennai port is closed for 10 days"; the system shows which orders become late,
which raw materials are behind them, and compares fix options by late orders and extra cost. Nothing changes in
the plan until a named person approves it.

## What the pilot includes

- Read-only connection to your ERP (items, suppliers, bill of materials, orders, stock, open purchase orders).
- Port-closure scenarios, plus the fixes of air freight and switching supplier.
- Baseline vs options table, list of late orders with root cause, scenario history.
- A plain-language assistant that can create draft scenarios and explain the results. It cannot approve anything.
- Approval by a named person, an audit log of who did what, and a signed notification to your systems on approval.

## What it does not include

- Writing back to the ERP, or any automatic ordering or customer messages.
- Multiple plants, capacity limits, working calendars, one supplier per material only.
- Disruptions other than port closures (supplier failure, demand spike): next phase.
- Production hosting, HTTPS, multi-factor sign-in and an outside security review (logins and three roles exist since week 4).

## Evidence so far (synthetic data, seed 42; none of this is a real-world result)

- Planning engine written from scratch: baseline 98.1% of 2,084 orders on time (40 late).
- A 10-day Chennai closure from day 0: 43 late orders; 20 days: 115; 30 days: 222; 60 days: 561. Air freight on the three main bottleneck materials brings the 10-day case from 43 to 35 late
  orders for 1,700 cost units; switching supplier made it worse (47), because the alternate's lead time is longer.
- Assistant tested on 45 scripted questions: 43 passed after fixes (the first 36: 23 at the start, 34 later). The 9 held-out questions are no longer
  clean, so treat these results as optimistic. Only one model (qwen3:8b, run locally) was tested.
- A live check after the evals showed the assistant stating fix results it had not tested. A code check now tests any fix it describes; on 9 new
  cases it went from 7 to 9 passing, and the full set is 43 of 45. Details and caveats in `LIMITATIONS.md`.
- 279 automated tests pass. The real plan was never changed in any evaluation run.

## Success measure to agree with the customer

Time from "disruption reported" to "a defended option in front of the approver", measured on 5 real past disruptions, against today's time.
Secondary: share of the assistant's answers where every figure traces to a calculation (currently checked automatically for numbers and ids).

## Risks and how they are handled

| Risk | Handling |
|---|---|
| Real data is messier than synthetic data | Week 1 of the pilot: run on an anonymised export and report where the engine disagrees with the ERP's own plan. |
| Model gives a wrong number or acts beyond its role | Numbers are checked against tool results; the assistant has no approve tool; approval is a separate human step. |
| Security review of the integration | Read-only, no write-back; integration guide for IT; known gaps listed in `LIMITATIONS.md`. |
| Outdated supplier lead times in the ERP | Surfaced in week 1; the Copilot uses the data as given and does not correct it. |

## Proposed timeline

- Week 1: connect to a copy of the ERP data, validate the baseline plan against the ERP's own.
- Weeks 2 to 3: replay 5 past disruptions, compare with what actually happened.
- Week 4: planners use it live on shadow cases; review the success measure and decide on the next phase.

## What we need from you

A read-only ERP user, one planner for two 45-minute sessions a week, an anonymised export for week 1, and a security contact.
