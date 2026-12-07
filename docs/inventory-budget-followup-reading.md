## How to read this (written by hand after seeing the tables)

Experiment 2, how much can a plain formula still gain?
- Very little. On the test portfolios the wide search beat the 64-setting tuned formulas by 2.2% at budget 0.5 (range -4.3% to -0.4%, the only clear gain), by 0.6 to 1.0% elsewhere with ranges that include zero, and it was 3.4% WORSE at budget 0.9 (range +0.7% to +6.1%). A search 9 times as wide and a practice set 4 times as large did not reliably help, so the 64-setting formulas were already close to the plateau of this kind of formula.
- The practice costs in the settings table (for example -28.5% against -23.3% at budget 0.5) are not comparable across the two searches, because they were measured on different practice portfolios. Only the test rows are comparable.
- At budgets 0.5 and 0.7 the winning buffer was 0.1, the smallest value tried (the earlier search also sat on its smallest value, 0.3). The formulas want almost no safety stock under a tight budget, and a buffer below 0.1 was not tried, so there may be a little more to gain there.
- The 0.9 result shows how noisy this is: more searching made the test result worse. Differences of 1 to 3% between any of the formula variants are within what changing the practice or test portfolios does, and should be read as ties.

Experiment 1, does starting from the tuned formula let the agent improve on it?
- Mostly no. Ordinary lead times, agent on the tuned formula against the tuned formulas: budget 0.5 +0.5%, -0.3% and -3.3% (only run 3's range excludes zero); budget 0.7 +7.7%, +2.7% and +3.6% (all three worse); budget 0.9 +8.1%, +4.4% and +6.3% (all three worse). In the four-week slowdown it is worse in 8 of the 9 run-and-budget cells; in 4 of those 8 the range includes zero (budget 0.5 runs 1 and 2, budget 0.7 runs 2 and 3), and the ninth (budget 0.5 run 3, -0.2%) is a tie.
- The one clearly better result, budget 0.5 run 3, has two sibling runs that are level or slightly worse. Reporting it alone would be picking the best of three; the honest summary at budget 0.5 is 'about level'.
- Training from the tuned formula made the three runs disagree MORE (budget 0.7: +2.7% to +7.7%), so single runs are less trustworthy than the earlier comparison suggested.
- Against the earlier agents (which started from the untuned formula) the picture is mixed: better at budget 0.9 (about +4% to +8% against +8% to +10%), no better at 0.5, and worse in the four-week slowdown at 0.7 (+1% to +4% against -2% to -4%), so that earlier slowdown 'hint' was not reproduced by an agent built on a better base.
- At budget 0.9 the agent still leaves about a quarter of the money unused (76 to 78% against 83% for the tuned formulas), even with the tuned formula as its starting point. That points at the learning, not the starting point.

What this does and does not show
- Both experiments agree with the explanation that there is little left to gain over a well-tuned formula in this setup: a wider formula search found at most about 2%, and an agent that starts level with the formulas did not find consistent gains.
- That is evidence, not proof. The agent can only scale each item's order; it is one algorithm with one set of settings trained for 1.5 million steps; differences of a few percent are close to the noise. An agent that fails to learn and a problem with nothing left to learn would look the same in these tables.
- Everything depends on the assumed cost rates and the three budget levels. No sensitivity run has been done.
