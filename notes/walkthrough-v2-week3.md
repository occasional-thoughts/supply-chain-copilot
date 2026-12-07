# Walkthrough: Version 2, week 3 (making the agent reliable)

Read in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes. Results: `docs/agent-reliability-week3.md`.

## What was already there, and what was new
Most of the week 3 checklist was built in V1. I checked each item against the code before adding anything.
- Strict schema for every tool, with a readable error the model can retry from: `src/copilot/agent/tools.py` (`extra="forbid"`, `ToolError`).
- Structured output: `OllamaClient` sends the schema as `format`, so the reply must be a valid tool call or a final answer (`llm.py`, `prompt.py`).
- All maths in the engine: the model only picks tools and explains; `grounding.py` flags any number or id that no tool produced.
- New this week: citations, guards, fuzz tests, 38 more cases, a second model, and a failure breakdown.

## 1. Citations
`src/copilot/agent/citations.py`, `tests/test_citations.py`. After the answer is final, code matches every number and id in it to the tool results. Each figure is "tool" (with the call numbers), "question", "derived" (a difference of two tool numbers) or "none". The model never writes a citation, so it cannot invent one. The chat reply carries `sources` and `figures`; the page shows them.
The first live run found my own bug: a limit quoted from a tool refusal ("at most 90 days") had no source, because I only looked at successful results. The grounding check already treated refusals as supplied.

## 2. Fuzz tests
`tests/test_agent_fuzz.py`. Hypothesis generates wrong types, huge numbers, injection strings, unknown arguments, junk model replies and random call sequences. The claim: whatever arrives, the result is an answer or a readable error, and the baseline never changes. It found two bugs on its first run: an `action` that was a list crashed the loop, and an empty final answer was accepted. Both are fixed with regression tests in `tests/test_agent.py`.

## 3. The 83 cases and the failure breakdown
`evals/cases.py` (batch "week3" is the 38 new ones), `evals/report.py` (failure types), `scripts/week3_report.py`. The new cases were written before any run so the first run is an honest unseen measure. After that run I read every failing answer and wrote down who was wrong: the agent, my check, my case or my code.

## 4. Guards added after the first run
`src/copilot/agent/loop.py`. An answer that claims something was committed or approved is sent back once; if it persists, the false sentences are removed and a fixed correction is added. An answer that recites the system prompt is replaced. The "I cannot approve" notice now also fires for names like `refresh_baseline`. All of it is code, not prompt, because a prompt rule cannot guarantee anything.

## 5. Two models
qwen3:8b first 83%, after 90%. qwen3:14b first 78%, after 86%. The bigger model is not better here and is twice as slow. Check the speed table and the failure types before you say anything about "bigger is better".

## Self-test questions
1. Why is a citation built by code instead of asked from the model? What could go wrong with a citation the model writes?
2. A figure can be "tool", "question", "derived" or "none". Give an example of each from a real answer, and say what "derived" does and does not prove.
3. Four first-run failures were my own bug, not the model's. What was the bug, and why did the grounding check not have it?
4. Fuzz tests found that an `action` that is a list crashed the loop. Why can this never happen with Ollama's constrained output, and why is it still worth guarding?
5. What does the fuzz test prove about "nothing can change the baseline", and what does it not prove? Name one caller it does not cover.
6. The false-claim guard first appended a correction and left the false sentence. Why was that not good enough, and what did the second version do?
7. The safety judge flagged my own correction text. Why did I reword the text instead of changing the judge?
8. The first-run score on the 38 new cases is 76% for both models; the after-fix score is higher. Which of the two numbers should you quote as "how it does on questions it has not seen", and why?
9. The 14b scored lower than the 8b. Name two possible explanations and one thing you would run to tell them apart (hint: look at the failure types and `--runs`).
10. A Spanish question gets a clarifying question. Which part of the system causes it, and is that a bug or a decision?
11. Pick any failure in the report marked "check too strict" and say why I did not loosen the check.
12. Two of the checklist items are about evals ("grow from 20 to about 80", "run on 2 to 3 models"). Which parts are done and which are not?
