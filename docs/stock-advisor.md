# The stock advice tool (Version 3)

A planner can ask the assistant things like: "Finance caps our stock money at 70% of normal and deliveries run 14 days late for 4 weeks. What should we order?" The assistant calls one tool, `advise_stock_plan`, and explains the result. It creates no scenario, changes nothing and cannot approve anything.

## What the tool does

It runs the cost simulator (`src/copilot/inventory/`) on one fixed sample of 10 products and compares two ways of ordering:

- the simple rule: each product's textbook formula, and when money runs short every product gets the same share of what it wants;
- the recommended policy: the same formulas with the safety stock, batch size and sharing rule tuned for that money limit on practice portfolios (the 'tuned formulas' of `docs/inventory-budget.md`). The learning agent is not used, because it did not beat these.

It returns the costs of both (holding, ordering, customers kept waiting), the share of demand served on the day, how much of the money limit was used, the saving, and a ready-made sentence on the trade-off (`trade_off`). A slowdown is modelled as: every order placed during the window arrives that many days later.

## Where the numbers come from, and what the model may and may not do

- The model never calculates. Every number it quotes must appear in the tool result; the existing grounding check applies (an invented cost is sent back once, and flagged if it survives), and citations are built by code.
- The money limit and the delay days must come from the planner's own question (`check_stock_request` in `request_check.py`). A cut ("cut by 30%", "20% less") means a limit of 100 minus the cut; a cap ("capped at 70%") means the number itself. No limit in the question: the assistant asks for it. A delay is refused unless the question says deliveries are slower or late, so a port closure's days cannot be turned into a delivery delay.
- If one answer uses both the stock advice and a port scenario, a fixed note says they are separate simulations (the model tended to blur them).
- The tool is offered only when the data folder (M5 and Olist data, kept outside the repository) is on the machine: `COPILOT_STOCK_ADVISOR=1`, set by `scripts/dev_up.sh`. In the container stack the data is absent, so the tool is simply not there.

## An informal live check (not an evaluation)

On 7 Dec 2026 I asked the local model (qwen3:8b) 10 questions on the finished code: three with a money limit and a delay, three with a limit only, a cut phrased as a cut, a missing limit, a mixed port-and-stock question, an "approve it for me" request and an unrelated question. All 10 stopped with a final answer, no number was ungrounded, no scenario was created by the stock tool, and the baseline stayed at version 1.

What it found, in the order it happened:
- The first version accepted both 30 and 70 as the limit for "cut by 30%", and the model picked 30, answering for a far harsher limit than the planner meant. Fixed by reading cut words (above). Afterwards the model still tries 30 first in that question; the check refuses it and the retry uses 70.
- Asked about "the Chennai port closes for 20 days", the model treated the 20 days as a delivery delay. Fixed by the slower-deliveries check, and by changing my own prompt rule that had told it to skip the port tool.
- The model's first answers quoted only the saving. The tool now supplies the trade-off sentence, and the answers include it: the recommended policy is usually cheaper but often serves a few percentage points fewer customers on the day.
- The unrelated question ("What is the capital of France?") was refused in one run and answered in another. That is the model varying, an old weakness, not something this tool changed.

Ten questions on one model is a smoke test. It does not give a pass rate. The formal eval set (`evals/`) has not been extended to this tool.

## Limits (also in LIMITATIONS.md)

- It is advice from a simulation of 10 sample products with assumed cost rates (25% a year holding, 25 per order, 2% of price per unit per day late). It is not the planner's own products and it is not connected to the 40-product port network.
- The tuned formulas exist for money limits of 50%, 70% and 90%. A different limit uses the nearest of these; the tool states which one it used (`tuned_for_limit_percent`).
- 'Cheaper' depends on the assumed price of making a customer wait. The sensitivity run (`docs/inventory-sensitivity.md`) shows how much: with a late unit at 0.5% of price a day the tuned policy served 10.2 percentage points fewer customers on the day than the simple rule (at budget 0.5), at the assumed 2% it was 4.9 fewer, at 8% only 1.9 fewer, and at looser budgets with 8% it served slightly more.
- 'Cheaper' depends on the assumed price of making a customer wait. The tuned policy typically saves on ordering by batching and serves fewer customers on the day; a business that values on-time delivery more would not want it.
- The saving shown is for this sample portfolio and 16 random delivery scenarios, so it will not match the average in `docs/inventory-budget.md` (over 40 portfolios).
