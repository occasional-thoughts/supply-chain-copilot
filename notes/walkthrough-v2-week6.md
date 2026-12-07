# Walkthrough: Version 2, week 6 (extension: real delivery times, Olist)

Read in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes. Numbers: `docs/olist-delivery-analysis.md`, `docs/olist-data-quality-report.md`, `docs/olist-shock-demo.md`.

## What was there before
Lead times in the project were invented (generator) and the only real data was demand (M5). Nothing real said how delivery times actually behave: how spread out they are, whether they slow down in bursts, and how well a promised date holds.

## 1. The data and its licence
Olist: real orders from a Brazilian marketplace with a timestamp for every step and the delivery date shown to the customer. The zip was already in your Downloads folder; I unpacked it into the data folder outside the repository, same rule as M5 (CC BY-NC-SA: aggregates only in the repo).
Reviews (text written by people) and geolocation were not read because delivery times do not need them. Taking only what you need is a privacy habit worth keeping.

## 2. Cleaning with counts (`src/copilot/realdata/olist.py`)
Each order is given to the first rule it breaks, so the counts add up. Excluded: not delivered (2,963), no delivery date (8), no dispatch date (1), dispatched before purchase (165), delivered before dispatch (23). Impossible orderings are removed.
One decision to be able to defend: 1,199 orders had an approval time missing or later than the hand-over. I first excluded them, then saw it was 1.2% of orders and that late logging is a plausible reason, so I kept them and left only the handling time empty. Exclusions can bias a result; the safest exclusion is the smallest one that removes only the impossible.

## 3. Survivorship: only delivered orders
Orders that never arrived are not in the table. So every on-time share is too high. Say it every time you quote one.

## 4. Slow periods (`episodes.py`)
Group orders by the week placed, compare each week's median delivery time with the typical week, flag weeks 1.3 times slower or more, and join consecutive ones. The threshold was fixed before looking at the list. It split one slow stretch in Nov to Dec 2017 into two single weeks; I left that visible instead of tuning it. The data gives when and how much, never why.

## 5. Scoring a promise (`promises.py`)
A promised date is a forecast. Score it on orders the method has not seen (placed in 2018), the same orders for every method. Two numbers together: coverage (arrived by the date) and promise length. A long enough promise is always met.
Methods: the shop's own date, a static route percentile learned from 2017, and a rolling percentile over the last 28 days of deliveries on the route.
Look-ahead: a rolling promise may only use orders delivered BEFORE the new order was placed. A parcel placed today is not delivered for days, so a slowdown shows up late. The test deletes the future and checks the promise does not change. I also broke the code on purpose (looking 30 days ahead) to check that test fails; it did, after I strengthened it, because my first version of the test could not fail.

## 6. The result nobody wanted
The shop's own date and the static 95% promise land almost on the same trade-off. The rolling method keeps coverage nearer its target in slow months but is longer afterwards. There is no clear winner and no method here beats what the shop already did. That is the finding. A result that says "my idea is not better" is more believable than one that always wins.

## 7. A real-sized shock on a synthetic chain (`scripts/run_olist_shock.py`)
Only the relative size of the slowdown (x1.41 average, x1.5 peak) is borrowed. Applied to every raw material, permanently. It overstates a four-week episode and tests how much slack the plan has, which is very little: a 10% stretch takes late orders from 40 to 103. It is a sensitivity check, not a forecast.

## Self-test questions
1. Why is an on-time share computed from this table too high?
2. Which orders were removed, which were kept with a note, and why were the approval-time cases not removed?
3. What does "no look-ahead" mean for the rolling promise, and how does the test prove it?
4. Why must coverage and promise length be read together?
5. Why did the static promise lose coverage in February and March 2018?
6. Why does the rolling promise stay long after a slowdown ends?
7. The shop's own date and the static 95% promise perform about the same. What does that tell you, and what does it not?
8. The slow-period threshold split one stretch in two. Why did I not change it?
9. What part of `docs/olist-shock-demo.md` is real and what part is not?
10. Why can Olist not be used to say anything about ocean-freight lead times?
11. What did the licence decide about where the files and the reports live?
12. In two sentences: what did Olist add to the project, and what must you not claim from it?
