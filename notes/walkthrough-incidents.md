# Walkthrough: incident response (a disruption arrives, the system investigates, a person decides)

Read `docs/incident-response.md` first, then this. Tick the CHECKLIST boxes only when you can explain the item without the notes. Numbers: `docs/incident-response-eval.md`. Everything runs on the generated network; costs are made-up units.

## Words you need first
- Incident: one disruption notice (a port, a number of days) and everything that follows from it.
- Investigation: the steps the system runs by itself when a notice arrives. It is code, not a language model improvising.
- Decision memo: the one-page result of an investigation, for an approver.
- Frontier: the list of responses where each costs more than the one before and leaves fewer late orders. You choose a point on it.
- Greedy search: add the best-looking option, then the next, and never take one back. Fast, not guaranteed best.
- Stale: the memo was written for a baseline that has since changed.
- Lock: the rule that only one request at a time may change the shared plan.

## 1. Why this exists
Before, a person had to open the app, simulate the closure, ask for fixes, compare them and decide. That makes the system a calculator waiting for questions. With an incident, the notice itself starts the work, and the person's time goes to the one thing a machine should not do: deciding.

## 2. The flow
Notice in (`POST /incidents`, planner) -> background investigation -> memo -> `awaiting_approval` -> an approver approves or rejects. Nothing touches the real plan before that last step.
Walk through `incidents.investigate`: build the closure scenario, read the damage, stop early if no order gets later, run the search, save the best response as a child scenario, write the memo.

## 3. The response search (`src/copilot/response/solver.py`)
Options are per raw material: air-freight it or buy it from the fastest unaffected supplier. The engine's old fixes did ten materials as one block; this looks at each one on its own, so it can pay for the five that matter and skip the rest.
Every number comes from re-planning the whole order book with the real engine (about 0.35 s each). The greedy loop: try each option alone, rank by late days saved per cost, add while it helps, keep the path as a frontier, pick the cheapest point that meets the target, then trim (drop options that add nothing, swap air for the cheaper switch).
Know its weakness: it never tries an option that helps nothing alone, so two options that only help together can be missed.

## 4. What the evaluation says (`docs/incident-response-eval.md`)
Read the two parts. Part A compares the search with the engine's two ready-made fixes across ports and durations; Part B compares it with trying every combination on small cases. Say what it shows and what it does not: one generated network, five materials in the exhaustive check, no comparison with a commercial tool.

## 5. Where the language model is
Only in the short summary at the top of the memo, and only if you switch it on. Its text is kept only if every number and id in it is in the memo's facts, it is not too long and it does not claim an action. Otherwise a template is used and the memo says so. The free-text note on an incident is never shown to the model (a notice from outside could contain instructions).

## 6. Safety
- Baseline untouched until an approver decides (tests compare the plan before and after).
- The approver is the logged-in user, not a name in the request.
- Stale guard: if the baseline changed after the memo, approval is refused (409) and you must re-investigate.
- The search runs without the shared lock, so the app stays responsive. The assistant tool does not (it holds the lock for up to about 40 s): know the difference.
- One investigation at a time, a limit on open ones, and a restart marks unfinished incidents failed.

## What you can say, and what you must not
Say: "A disruption notice starts an investigation on its own: it measures the damage with the planning engine, searches for the cheapest combination of fixes that keeps service at a target, and writes a decision memo. It changes nothing until a named approver approves, and it refuses to approve a memo written for an older plan."
Say: "The search is greedy. I measured it against trying every combination on small cases."
Do not say: that it finds the optimal response; that the costs are real money; that it reads real news feeds; that the language model decides anything.

## Self-test questions
1. What does the system do between receiving a notice and an approver seeing a memo? Which steps use a language model?
2. Why does `POST /incidents` return 202 and not the memo?
3. What happens when a closure does not make any order later? Which status, and why is that a useful answer?
4. Why look at each material on its own instead of ten at a time? What does it cost?
5. Explain the greedy search in your own words. Name one thing it can miss and say how the evaluation measures that.
6. What is a frontier, and how is a point on it chosen? What happens if no point meets the target?
7. Why does the investigation run its slow part without the store lock, and what would a user notice if it did not?
8. What is a stale memo? Give the sequence of events that creates one, and what the API does.
9. Why is the approver's name taken from the login and not from the request?
10. Why is the incident's free-text note never shown to the language model?
11. What three checks must the model's summary pass to be kept? What is shown when it fails?
12. How does the assistant tool `find_best_response` differ from the incident route? Which one blocks other requests, and for how long?
13. What did Part B of the evaluation measure, and why only five materials?
14. Approving a response also commits the closure itself into the baseline. Why is that right, and why does it need a person?
15. In two sentences: what did this add, and what must you not claim about it?
