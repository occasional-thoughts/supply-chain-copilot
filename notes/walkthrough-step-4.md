# Walkthrough: scenario branching (V1 step 4)

The idea that interviewers remember: a scenario is not a copy of the data. It is a short list of
changes (a diff) applied on top of the baseline, so many what-ifs can exist side by side cheaply and
the baseline can never be damaged by accident.

Read in this order, and explain each file out loud.

## 1. `src/copilot/scenarios/changes.py`: the edits

Each change takes a Dataset and returns a NEW one. The original is never touched.
- PortClosure: sea shipments that would arrive during the window wait until the port reopens.
- SetLeadTime: a longer or shorter lead time for one item.
- AirFreight: faster, dearer, and it skips the port. Applies only to orders needed inside a window.
- SwitchSupplier: buy from someone else, for orders needed inside a window.
- AddStock and ExpediteReceipt: more stock now, or pull an order already on its way forward.

Each change also knows how to turn itself into a dict and back (needed for the API in step 5).

Be able to explain: why a closure is a time window and not a longer lead time forever. (Version 1 of
this step used a permanent lead time increase, which was wrong: a port that reopens stops causing
delays.)

## 2. Engine additions in `planning/engine.py`

- `_shift_past_windows`: a shipment arriving inside a blockage waits until the day after it ends.
- Overrides apply by NEED date, not release date. That avoids a circular problem: the release date
  depends on the lead time, which depends on the override, which depends on the release date.

## 3. `scenarios/store.py`: the store and the approval gate

- `materialize(id)`: baseline + parents' changes + own changes. This is how a diff becomes a dataset.
- `commit(id, approved_by)`: the ONLY way to change the baseline. It refuses without a named approver.
  Later, the AI agent will have no way to call it without a human.
- After a commit, scenarios that branched from the committed one are re-pointed at the new baseline.
- Every create, change and commit is logged with who did it.

## 4. `scenarios/compare.py` and `scenarios/fixes.py`

- `compare`: late orders, on-time rate, orders newly late, orders recovered, extra cost, versus the
  baseline or versus another scenario.
- `propose_fixes`: rules, not AI, find the raw materials that made orders later and propose air
  freight or a switch of supplier. The agent in step 6 will only choose among these, so every number
  comes from the engine.

## Try it

```
.venv/bin/python scripts/run_scenario_demo.py
.venv/bin/python -m pytest -q
```

## What the numbers say (synthetic data, seed 42)

- A 10-day closure starting on day 0 costs only 3 extra late orders, because stock already on hand
  covers the first weeks.
- The same closure starting on day 28 costs far more, and longer closures cost a great deal more.
  Timing and length matter more than the label "closed".
- Air-freighting the few materials the closure hurt helps. Switching to the alternate supplier
  slightly HURTS, because its lead time is longer than these items had before. The engine says so,
  and a good planner should hear it.

## Self-test

1. Why does a scenario store changes instead of a full copy of the data?
2. Why can creating or planning a scenario never change the baseline? Where in the code is that guaranteed?
3. Why must `commit` need a named approver, and what would go wrong if the agent could call it?
4. A shipment would arrive on day 12 and the port is closed days 8 to 14. When does it arrive, and how late is an order due on day 12?
5. Why does the same 10-day closure hurt more when it starts later?
6. Why does an override apply by need date and not release date?
