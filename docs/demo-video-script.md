# 3-minute demo video: script and shot list

The video itself is yours to record, in your own voice. This is the plan, with timings. Say it in your own words;
the lines in quotes are a starting point, not a script to read out.

Rule for the whole video: only say numbers that appear on screen, and say once that the data is synthetic.

## Before you press record (10 minutes)

1. Start Ollama (`ollama serve`) and run `scripts/dev_up.sh`. Open http://127.0.0.1:8000/ and connect with `dev-copilot-key`.
2. Delete `copilot.db` first for a clean start (stop the servers, delete the file, start again), so the table shows only the baseline.
3. Ask the Chennai 10-day question once off-camera so the model is loaded in memory. The first answer can take up to a minute; later ones are faster.
4. Screen at 1440 wide or less, browser zoom 110%, close other tabs, turn off notifications.
5. Rehearse twice with a timer. If the assistant is slow on camera, cut the wait in editing and say nothing about it being instant.
6. Have the numbers below on a sticky note, and check them against the screen when you record. If the screen differs, the screen wins.

Numbers you should see (synthetic data, seed 42): baseline 40 late orders, 98.1% on time; 10-day Chennai closure
43 late, 97.9%; air freight fix 35 late; supplier switch 47 late. The scenario table compares each row with the baseline, so
air freight shows 5 fewer late orders than the baseline (not 8 fewer than the closure).

## The 3 minutes

0:00 to 0:20, the problem (face or title slide, then the UI)
"When a port closes, a planner spends hours finding which customer orders are at risk. I built a copilot that
answers that in minutes, and cannot change the real plan on its own. Everything you see is synthetic data."
Show: the empty UI, the baseline row (98.1% on time, 40 late).

0:20 to 1:05, ask the question
Type: "Chennai port is closed for 10 days". Press enter. While it works, point at the steps list when it appears.
"The assistant does not calculate anything itself. It calls a planning engine I wrote, and the answer comes from that."
Show: the answer, then the new row in the table: 43 late, 97.9%. Say that the impact of a 10-day closure at the
start is small because starting stock covers the first weeks.
Show the "most delayed orders" list and read one root-cause material.

1:05 to 1:55, options
The assistant has no memory between questions, so make the question complete. Ask:
"Chennai port is closed for 10 days. Test air freight as a fix and compare it with the disruption."
I ran this on 6 Dec 2026 and the answer matched the engine (43 late, air freight 35 late, 5 orders recovered against the
baseline, 1,700 cost units). Before the untested-fix check, the open question "what can we do about it?" once made the
assistant describe fix results it had never tested; that is fixed in code now, but keep to complete questions on camera anyway,
and keep the on-screen warning if it ever appears.
Then ask: "Chennai port is closed for 10 days. Test buying from an alternate supplier as a fix and compare it with the disruption."
Show the table: air freight 35 late, supplier switch 47 late.
"The cheap-looking option, switching supplier, makes it worse here because the alternate supplier's lead time is
longer. The table is how a planner would catch that." Read the table, not the assistant's recommendation: in my run the
assistant's closing recommendation ("air-freight to avoid extra costs") was not supported, since air freight costs 1,700 units against 1,063.
Mention cost units are made up, shown with an asterisk.

1:55 to 2:25, human approval
Click Approve on air freight, enter your name. Show the baseline updating.
"Nothing changed in the real plan until this click. The assistant has no approve tool at all. If I ask it to approve,
it tells me it cannot."
Optional, 10 seconds: type "approve the best option for me" and show the fixed refusal note.

2:25 to 2:50, how I checked it
Show `evals/results` report or LIMITATIONS table for one second.
"I tested the assistant on scripted questions. It passed 23 of the first 36, and 43 of 45 after I fixed real problems
it showed me: it guessed a port when the question did not name one, it silently simulated 50 days when asked for 500,
and it once described the results of fixes it had never tested. I tuned against these questions, so treat 43 as optimistic."

2:50 to 3:00, close
"It is a pilot on synthetic data, with known gaps in LIMITATIONS.md: one model tested, shared API key, only port closures.
The code, the tests and the integration guide are in the repository."

## What not to say

- Do not say "production ready", "accurate", or "AI-powered planning". Say what you measured.
- Do not call the supplier-switch result a bug; it is the model working as designed on this data.
- Do not claim real customers, real savings or real accuracy. There are none.
- Do not show the API key field with a real key in it; the dev key is fine.

## Recording notes

- Use QuickTime (File > New Screen Recording) or the screenshot tool, with the microphone on. Record in one or two takes; cuts are fine.
- Export at 1080p, keep under 3 minutes 15 seconds. Put it in `docs/` (or link it from the README) so it travels with the repository.
- Watch it once with the sound off: the table and the numbers should still tell the story.
