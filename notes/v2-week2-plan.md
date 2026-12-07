# Version 2, week 2: deeper planning logic and forecasting at scale (plan, 6 Dec 2026)

Done when (CHECKLIST.md): the engine respects capacity and calendars, and you can state forecast error vs baseline.

## Rule for the whole week: V1 results must not move

Every V1 number (40 late orders in the baseline, 43 / 115 / 222 for Chennai closures of 10 / 20 / 30 days) and every eval ground truth comes from the
all-default dataset. So each new feature is an opt-in field whose default reproduces the old behaviour exactly. The test suite and the eval ground
truth are the proof: they must pass unchanged.

## 1. Working-day calendars and holidays

- `WorkCalendar` (weekend days, holiday dates): working-day arithmetic forward and backward.
- `Item.lead_time_unit` is "calendar" (default) or "working". Dataset has an optional calendar. A working-day lead time is counted on that calendar.
- Convention (so release and receipt dates agree): a requirement due on a non-working day must be ready the previous working day; production starts on a working day; receipt is N working days after the start.
- Properties tested with Hypothesis: result is a working day, counts exactly N working days, is monotonic, forward and backward are inverses on working days.
- Effect to expect: the same numeric lead time takes longer in calendar days, so more orders are late. That is the point, and I will report it, not hide it.

## 2. Plant capacity

- `Resource` (a work centre with hours per working day). A make item names its resource and the hours one unit needs.
- Finite-capacity scheduling inside the engine: a make order cannot finish until its hours fit into the days its resource has free, orders served in need-date order (earliest due first). Lateness then flows to customer orders through the existing cause chain.
- Rough-cut view for planners: the load each resource would carry if capacity were infinite, so overload is visible even when it is later absorbed. Overload is flagged per resource and day.
- "Propose shifting production earlier": a linear program (PuLP with HiGHS) that spreads each order's hours over earlier days to fit capacity, minimising how much earlier than needed everything is built (holding). The proposal is turned into lead-time overrides and RE-PLANNED by the real engine, so the claimed improvement is measured, not assumed.

## 3. Second supplier with an order-splitting rule

- An item may have an alternate supplier (own lead time), a split share for the primary and a minimum order size for splitting.
- Rule: if the primary's shipment would land inside a known blockage and the alternate arrives earlier, the whole order goes to the alternate; else if the order is at least the minimum, it is split by the share in whole lots (the primary's share is rounded up to whole lots and the alternate gets the rest, so the parts add up to the rounded order); else it goes to the primary.
- Properties tested: parts always cover the requirement, every part is a multiple of the lot size, no split below the minimum, no supplier when the item has none (stays unsourced and is reported), zero demand plans nothing.

## 4. Forecasting at scale

- statsforecast on the cleaned M5 weekly series: naive, seasonal naive, window average, ETS, and the intermittent-demand methods (Croston, ADIDA, IMAPA, TSB). Same backtest as week 1 so the numbers are comparable.
- Report WAPE against the naive baseline, pooled and by category and department.

## Tests and honesty

- Tests for every rule, including zero demand, no supplier, zero capacity, and holidays that fall on the due date.
- All results labelled synthetic or real as before; new features are exercised on the synthetic structure (capacity, calendars and second suppliers are invented numbers, because M5 has none).
- `LIMITATIONS.md` gets a week 2 section with what is not modelled.

## What changed while building it (written afterwards)

- The calendar module lives in `src/copilot/workdays.py`, not in `planning/`, because `models.py` imports it and `planning/__init__` imports the engine (a circular import).
- The first build-earlier program took component arrival dates as fixed. On the 95% case it moved 2 orders and fixed nothing, because the late orders' components arrived just in time. The fix was to let the program ask for an earlier start anyway and let the engine pull the components earlier, in up to four solve-and-re-plan rounds. The re-plan then showed the real cost: more late orders caused by raw materials.
- Hypothesis found a wrong assumption in my own first property test (a calendar with only one working day a week makes "plenty of time" untrue). The property was rewritten as an exact statement: late if and only if the release day is before the first working day on or after today.
- Two hand-worked expectations in the supplier tests were my arithmetic errors (the engine was right); fixed with the working shown in the test comments.
