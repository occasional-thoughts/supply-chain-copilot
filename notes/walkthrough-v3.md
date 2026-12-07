# Walkthrough: Version 3 (costs, a shared money limit, a learning agent, stock advice)

Read in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes. Numbers: `docs/inventory-baselines.md`, `docs/inventory-budget.md`, `docs/inventory-budget-followup.md`, `docs/inventory-sensitivity.md`, `docs/stock-advisor.md`. Everything here is a simulation with assumed cost rates; real data supplies only the demand (M5) and the shape of delivery-time risk (Olist).

## Words you need first
- Holding cost: what it costs to keep stock on the shelf (money tied up, space). Assumed 25% of the item's price per year.
- Ordering cost: a fixed charge for every order placed, whatever its size. Assumed 25.
- Lateness (backorder) cost: a charge for every unit a customer waits for, per day. Assumed 2% of the price.
- Safety stock: extra stock kept in case demand or delivery runs higher than usual.
- Economic order quantity (EOQ): the batch size that balances ordering cost against holding cost. A textbook formula.
- Reorder point: the stock level (counting what is on order) at which you order again.
- Budget, money tied up: value of what is on the shelf plus what is on order, capped.
- Policy: a rule that turns what you see into an order.
- Heuristic or formula policy: a hand-written policy. Tuning: choosing its numbers by trying many.
- Reinforcement learning (RL), PPO: a program practises a game, is charged a cost for its choices, and adjusts a neural network to cost less. PPO is one standard method.
- Seed: the starting point of all the randomness in one training run.
- Baseline: the strongest simple thing a clever method must beat.
- Headroom: how much better than the baseline anything can get.
- 95% range (bootstrap): redraw the test portfolios thousands of times; the range of answers shows how much the result depends on which portfolios you drew. A range that includes zero means a tie.

## What was there before, and why V3 exists
The original planner orders exactly the shortfall, rounded, at deadline minus lead time. It has no costs, assumes fixed lead times, and has no idea what stock costs to hold. You said it was too basic. V3 asks the question properly: how much, and when, to order so that total cost is lowest while customers are still served.

## 1. The simulator (`src/copilot/inventory/sim.py`, `portfolio.py`)
One item or ten, simulated day by day for 182 days. Orders are reviewed once a week. A policy may only look at history up to yesterday, never at the future. Delivery time of each order is the usual lead time multiplied by a real ratio drawn from Olist (journey time over the route's median), so the spread is real even though the usual lead time is assumed.
Every policy is run on the same random delivery draws ("common random numbers"). Otherwise one policy could look better just by drawing luckier deliveries.

## 2. First finding: batching is almost the whole story (`docs/inventory-baselines.md`)
Ordering the exact shortfall every week (what the old planner effectively does) cost 173,834 in the test. Ordering in economic batches cost 47,323: about 73% cheaper, because every order has a fixed cost. After that, adding safety stock formulas (+0.8%), tuning per item (+0.9%) or learning lead times (+2.9%) did not help, and every range includes zero or is slightly worse.
So the weak reference was the old planner, and the fair reference is economic lots. This is also why a learning agent had little to beat in the single-item setting.

## 3. The money limit (`portfolio.py`, `protocol.py`)
Ten items share one budget on money tied up. When the formulas of all ten want more than the limit, someone must decide who gets stock. Two simple sharing rules: equal shares of what each wants, or the item with the least cover first. A third entry is the tuned formulas: the buffer, the batch size, the sharing rule and whether to learn lead times are chosen by trying 64 combinations on practice portfolios, separately for each budget level.
Budget is written as beta: a share of what the formulas would tie up with no limit. Beta 0.5 is a hard squeeze, 0.9 almost none.
The test: 40 portfolios of ten items the tuning never saw, the last 182 days (also unseen), 16 delivery draws each. Fixed before scoring.
Result: tuned formulas beat equal sharing by a wide margin when the budget is tight (equal sharing 28.8% dearer at 0.5, 11.8% at 0.7, 7.9% at 0.9).

## 4. The learning agent (`budget_env.py`, `scripts/inventory_budget_train.py`)
The game: each week, line up the items that want to order, most urgent first. For each item the agent sees one item and the state of the warehouse and answers with a number: how much of the formula's quantity to order (a third of it up to three times it). After all decisions a week passes and the agent is charged what it cost. Orders can never push money past the budget.
It is an adjuster of the formulas, not a replacement: answering "no change" gives the plain formula policy.
Three training runs with seeds 1, 2 and 3, same settings, 1.5 million steps each, practising only on the 200 learning items. Nothing was tuned on the test items.

## 5. The run that failed (`docs/inventory-budget.md`, last section)
The first version mapped the answer to a quantity with a clipped straight line, so every answer below a threshold meant "order nothing". Training improved for about 100,000 steps and then collapsed into doing nothing: roughly half of demand served on the day. A flat region gives the optimiser no signal, so once the agent wandered into it, it stayed. Replacing the mapping with factor = 3 to the power of the answer (smooth, never zero, exactly the formula at 0) fixed it.
Disclosure: those first agents had been scored on the test portfolios before I found the cause. The fix came from practice episodes only, and the retrained agents were scored once. This is written in the report. Do not hide a failed run and do not hide that the test set was looked at.

## 6. The result: the agent roughly ties and does not win
Ordinary lead times: about 2 to 3% dearer than the tuned formulas at budgets 0.5 and 0.7 (ranges mostly touch zero), 8 to 10% dearer at 0.9. The one hint of a win (four-week slowdown at 0.7, 2 to 4% cheaper) has ranges that include zero, so it is not a finding.

## 7. Why: two follow-up experiments (`docs/inventory-budget-followup.md`)
Chosen before scoring. (1) Start the agent from the tuned formula so it can only add to it. (2) Search the formulas much harder (576 settings, 120 practice portfolios) to see how much a plain formula can still gain.
Results: the wider search gained at most about 2%, and was 3.4% worse at budget 0.9. The agent built on the tuned formula was level at 0.5 and clearly worse at 0.7 and 0.9. This is consistent with there being little left to gain, but it is evidence, not proof: the agent can only scale each order, one algorithm and one setting were tried, and a failing learner looks the same as an empty problem in these tables.

## 8. Sensitivity to the assumed costs (`docs/inventory-sensitivity.md`)
Every cost rate is an assumption, so each was moved to a lower and higher value, one at a time, with the formulas retuned for each. Findings: "tune the formulas to the budget" held in all seven settings when the budget is tight and faded at 0.9. How big the gain is, and how many customers are served late, depends mostly on the price of a late unit: with cheap late units the tuned policy serves up to 10.2 percentage points fewer customers on the day, with expensive ones about 2 fewer. Learning agents trained at the base rates were never reliably better than retuned formulas and lost clearly when order cost or late-unit price moved away from what they learned.
Caveat in the report: in 15 of 21 settings the best buffer was the smallest value in the search grid, so the formulas' search was often cut short.

## 9. The stock advice tool (`src/copilot/inventory/advisor.py`, `agent/tools.py`)
The assistant gets one extra read-only tool, `advise_stock_plan`. It runs the simulator on a fixed sample of 10 products and compares the tuned policy with the simple equal-share rule. It returns costs, the share of demand served on the day, how much of the limit was used, and a ready-made trade-off sentence.
The model never calculates: every number it quotes must come from the tool result (the grounding check from V1 and V2), and the limit and delay days must come from the planner's own question. A cut ("cut by 30%") means 100 minus the cut; a cap means the number; a port closure's days are never a delivery delay.
The live check found two real mistakes the scripted tests could not: the model used 30 for "cut by 30%", and it treated a port closure's days as a delivery delay. Both are now blocked by code, not by a prompt request. Ten questions on one model is a smoke test, not an evaluation.
It is not connected to the 40-product port network. If an answer uses both, a fixed note says they are separate simulations.

## What you can say, and what you must not
Say: "I built a cost simulator on real demand and real delivery spread, tuned a strong baseline, tested whether reinforcement learning could beat it, and found it roughly ties. I checked that this did not depend on my assumed costs and I reported the failed first run."
Say: "The assistant calls the optimiser as a tool, but it never calculates. Code checks that its numbers and inputs come from the tool and the question."
Do not say: that RL beat the formulas; that the savings are real money; that the stock advice covers the port closure; that the percentages are a pass rate for the assistant.

## Self-test questions
1. Why is "order the exact shortfall every week" a weak baseline, and what actually made the biggest difference in section 2?
2. What are holding, ordering and lateness cost, and which of the three rates did I assume rather than measure?
3. What are common random numbers, and what would go wrong without them?
4. What does "a policy may only look at history up to yesterday" protect against?
5. What does beta 0.5 mean, in words a finance person would understand? Why does a tighter budget leave more for a clever method to win?
6. Why were the tuned formulas, not the untuned ones, the fair opponent for the agent?
7. Why train three agents with different seeds, and what does it tell you that all three agree?
8. What went wrong with the first agent, why did training improve and then collapse, and what fixed it?
9. The first agents were scored on the test portfolios before the cause was found. Why does the report say so, and what did I do to keep the retraining honest?
10. The agent was about 2 to 3% dearer at budgets 0.5 and 0.7. Why is that "about a tie", and what would make it a real difference?
11. What were the two follow-up experiments, and what does it mean that neither found a gain? Why is that not proof that nothing is left to gain?
12. What did the sensitivity run change my confidence in, and what did it show depends heavily on one assumption?
13. In 15 of 21 settings the best buffer was at the edge of the search grid. Why does that matter for any "the agent wins" cell?
14. Why can the assistant not simply tell the planner an order quantity from its own head? What stops it?
15. Give two things the live check found that the scripted tests did not, and say how each was fixed in code.
16. Why is the stock advice not the same analysis as a Chennai closure, and what does the assistant say when an answer uses both?
17. A planner says "finance cut stock money by 30% and deliveries are 10 days late for 3 weeks". Which numbers go into the tool, and which check would stop a wrong one?
18. In two sentences: what did V3 add, and what must you not claim from it?
