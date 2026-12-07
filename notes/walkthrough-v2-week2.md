# Walkthrough: Version 2, week 2 (calendars, capacity, second suppliers, forecasting at scale)

Read the code in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes. Results: `docs/v2-week2-results.md` and `docs/m5-statsforecast-eval.md`.

## The rule for the whole week
Every new feature is opt-in and its default reproduces version 1. `tests/test_week2_features.py::test_version_1_numbers_have_not_moved` pins 40 late orders in the baseline and 43, 115, 222 for Chennai closures of 10, 20 and 30 days. If a change to the engine moves those, something is wrong.

## 1. Working-day calendars
`src/copilot/workdays.py`, `tests/test_calendar.py`, `tests/test_working_days.py`.
- `WorkCalendar` knows weekends and holidays and counts working days forward and backward.
- Convention: a requirement due on a closed day must be ready the working day before (`ready_by`); work starts on a working day (`start_on`); receipt is N working days after the start. With those two rules the release and receipt dates agree.
- In the engine: `release_for` in `plan()` and the top of `_resolve`. Items opt in with `lead_time_unit="working"`.
- Hypothesis tests state properties for any weekend and any set of holidays. One of my first properties was wrong (a calendar with a single working day a week); Hypothesis found it with a counter-example.

## 2. Plant capacity
`src/copilot/planning/capacity.py`, `tests/test_capacity.py`.
- `CapacityBook` records hours booked per resource and day. `allocate` fills free hours from a start day and returns the day the last hour lands.
- In `_resolve`, receipt is the later of "start plus lead time" and the finish day from the booking. Orders are booked earliest need date first (the sort just before the resolve loop).
- `rough_cut_load` is the planner's early warning (infinite capacity); the finite schedule is what decides lateness. They can disagree, and the demo shows it at 80% utilisation.
- Zero capacity with work to do raises `NoCapacity`.

## 3. Build earlier (linear program)
`src/copilot/planning/buildearlier.py`, `tests/test_build_earlier.py`, `tests/test_week2_features.py`.
- Variables: hours of each order built on each open day. Constraints: all hours built, per-day capacity. Objective: least hours-days of earliness, plus a large penalty on hours that fit nowhere.
- The answer is turned into lead-time overrides and the engine plans again. The reported improvement is the engine's, never the program's.
- My first version failed on the 95% case (2 orders moved, nothing fixed). The reason is in `notes/v2-week2-plan.md`, last section. The fix works but has a price: more orders late because of raw materials.

## 4. Second supplier and splitting
`_choose_sources` in `src/copilot/planning/engine.py`, `tests/test_second_supplier.py`.
- Blocked primary and a faster alternate: everything to the alternate. Else split by share in whole lots when the order is big enough. Else the primary.
- A split sends part of every large order on the slower route, so it can make a quiet baseline slightly worse. The demo shows it (40 to 42) next to its benefit in a 30-day closure (222 to 57).

## 5. Forecasting at scale
`src/copilot/forecasting/sf_eval.py`, `scripts/m5_statsforecast_eval.py`, `tests/test_sf_eval.py`.
- statsforecast on the same 24,119 series and windows as week 1. First check: the library's naive and window average equal the project's own to nine digits. Without that check no new number is believable.
- `cross_validate` stops if any forecast is missing: pandas sums skip missing values, so a silent gap would shrink the error.

## Self-test questions
1. Why do release and receipt dates need `ready_by` and `start_on` to agree? Give a due date on a holiday and show what goes wrong without `ready_by`.
2. The same lead time of 5 gives 40 late orders in calendar days and 181 in working days. Is the plan worse? What would you check before telling a planner?
3. What is the difference between the rough-cut load and the finite schedule, and why can the first show overload while no order is late?
4. Why are orders booked earliest need date first, and what is one way that rule can still produce a poor schedule?
5. The first build-earlier program moved 2 orders on a case with 223 delayed orders. What was it assuming, and what did the fix change?
6. After the fix, late orders fell from 295 to 208 but stayed above the 181 you get with no capacity limit. Where did the extra lateness come from, and what table shows it?
7. Why is the proposal's result taken from re-planning and not from the linear program's own objective?
8. Walk through the splitting rule for a 70-unit order, lot size 10, share 0.6, minimum 50. How many units go to each supplier and why is the primary's part rounded up?
9. Name a case where the alternate supplier is blocked too, and say which branch of the rule applies.
10. Croston has almost no bias but a worse WAPE than naive. Explain using what WAPE rewards. Would a service-level measure rank it the same way?
11. Why does `cross_validate` raise on a missing forecast instead of leaving it out?
12. State the forecast error against the baseline for the whole set and for one category, in one sentence each, with the caveats you would add.
