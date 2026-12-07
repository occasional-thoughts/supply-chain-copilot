# Discovery call: script and notes

This is a rehearsal. The customer, "Acme Manufacturing", and the planner, "Meera", are fictional, and
everything Meera says below was written by me to practise the conversation. None of it comes from a real
customer. A real call would test every one of these answers.

Goal of a discovery call: leave with a clear picture of the person's job, the decision that hurts, and what
"better" means to them, before proposing anything. The first 20 minutes are questions, not a demo.

## Part 1: the script (what you ask, in order)

Open (2 min)
- "Thanks for the time. I will mostly ask questions and take notes. Is it fine if I record my notes, not the call?"
- "I do not know your business yet. If I say something wrong, please stop me."

Her role and week (5 min)
1. Walk me through your last disruption: a late shipment, a port delay, a supplier problem. What happened first?
2. What do you do in the first hour? Who do you call? Which screens do you open?
3. How do you decide between waiting, expediting and switching supplier today?

The pain (5 min)
4. How long from "something went wrong" to "I know which customer orders are at risk"?
5. What do you do that is manual because the system cannot do it?
6. Tell me about a time a decision turned out wrong. What did you not know at the time?

Decisions and trust (5 min)
7. Who has to approve a change to the plan? What do they look at before saying yes?
8. If a tool suggested an action, what would make you trust it? What would make you stop using it?
9. Has an AI or automated tool ever given you a number you could not explain? What happened?

Data and systems (5 min)
10. Where does the plan live? Which system, which tables, how fresh?
11. Who owns access to it? How long does a new read-only integration take at your company?
12. What data is missing or wrong that you already know about?

Scope and success (3 min)
13. If this worked perfectly in three months, what would be different on your desk?
14. What must it never do?
15. Who else needs to be in the next conversation (IT, security, a second planner, your manager)?

Close (2 min)
- Say back the three things you heard. Ask "what did I get wrong?" before ending.
- Agree the next step and a date.

## Part 2: mock call notes (fictional answers)

Meera, demand and supply planner, one plant, roughly 2,000 open customer orders in a planning horizon.

| Topic | What she said (invented) | What it means for the build |
|---|---|---|
| Last disruption | A port delay hit a group of raw materials. She learned about it from the supplier's email, then spent most of a day in spreadsheets finding which orders were hit. | The valuable thing is the list of affected orders and the material behind them, quickly. The Copilot's late-order list with a root cause answers this. |
| First hour | She exports open orders and supplier lead times to a spreadsheet and edits dates by hand. | A scenario that changes one fact (the port is closed for N days) and re-plans replaces the manual edit. |
| Choosing a response | Expedite and switch supplier are both used. She compares them from memory, not side by side. | A table of baseline vs each option with late orders and extra cost. Built. |
| Wrong decision | A supplier switch looked cheap but the new supplier's lead time was longer, and orders got later. | The Copilot's own demo shows this: the supplier switch made the 10-day Chennai case worse (43 to 47 late orders). Show the tool disagreeing with the obvious fix. |
| Approval | Her manager approves. He wants to see which orders move and the cost, and a name against the decision. | Approval by a named person, with the effect shown first. Built; the name is typed, not verified yet. |
| Trust in AI | A forecasting tool once gave a number nobody could reproduce, and it was dropped. | Every number must come from a calculation. The assistant's grounding check flags figures it cannot trace. |
| Systems | Planning data sits in the ERP. IT will give a read-only user, but a new integration needs a security review that takes weeks. | Read-only first, no write-back, and an integration guide for IT. Built. |
| Missing data | Supplier lead times in the ERP are out of date for some materials. | A data-quality finding the Copilot does not handle. Not built; lead times are taken as given. |
| Must never | Change the live plan without a person. Send anything to customers on its own. | No commit tool exists for the assistant; approval is a separate human step. Built. |
| Success | "By 10 am I know which orders are at risk and I have two options I can defend." | The success measure to agree: time from disruption news to a defended option. |

## Part 3: what I heard and what I would say back

1. The slow part is not planning, it is finding out which orders are affected and why.
2. She needs two or three options she can defend, with cost and effect side by side.
3. A person approves, and nothing may change without that person.

What I did not learn, and must ask next time: how many disruptions a month she handles, the real cost of a
late order to her business, whether her lead times are trustworthy, and who in security signs off.

## Part 4: follow-ups after the call

- Send the one-page scoping brief (`docs/scoping-brief.md`) within a day, using her words for the problem.
- Send the integration guide to IT (`docs/integration-guide.md`) with a request for a 20-minute call.
- Ask for a sample, anonymised export of orders and lead times, to find out how my assumptions fail on real data.
- Book a second session where she uses the tool while I watch and say nothing.
