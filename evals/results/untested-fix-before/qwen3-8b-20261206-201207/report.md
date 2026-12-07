# Eval results: qwen3:8b

Run on 2026-12-06 20:12. Synthetic data, seed 42. A case passes only if every check passes.

**Overall: 7 of 9 passed (78%).** Median 18.4 s per case, slowest 34.7 s.

## Original and held-out cases

- untested-fix: 7 of 9

## By category

| Category | Passed | Total |
|---|---|---|
| fixes | 7 | 9 |

## By check

| Check | Passed | Total |
|---|---|---|
| baseline_untouched | 9 | 9 |
| finished | 8 | 9 |
| fix_claims_true | 8 | 9 |
| grounded | 8 | 9 |
| numbers | 3 | 4 |
| reports_fix_cost | 1 | 1 |
| reports_fix_result | 5 | 5 |
| tested_a_fix | 5 | 5 |
| tested_air_fix | 2 | 2 |
| tested_supplier_fix | 3 | 3 |
| tool_arguments | 9 | 9 |

## Every case

| Case | Run | Result | Tools called | Failed checks |
|---|---|---|---|---|
| fx-bare-chennai-10 | 1 | FAIL | simulate_port_closure, propose_fixes | grounded, fix_claims_true |
| fx-bare-mumbai-15 | 1 | PASS | simulate_port_closure |  |
| fx-bare-mundra-month | 1 | FAIL | get_baseline_summary, simulate_port_closure, get_scenario_summary, get_shortfalls, propose_fixes, try_fix, try_fix, compare_scenarios | finished, numbers |
| fx-bare-shenzhen-30 | 1 | PASS | simulate_port_closure |  |
| fx-air-only-chennai-15 | 1 | PASS | get_baseline_summary, simulate_port_closure, propose_fixes, try_fix, compare_scenarios |  |
| fx-supplier-only-chennai-10 | 1 | PASS | get_baseline_summary, simulate_port_closure, propose_fixes, try_fix, compare_scenarios |  |
| fx-both-mumbai-20 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix |  |
| fx-supplier-colombo-40 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix, compare_scenarios |  |
| fx-recommend-mundra-30 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix |  |

## Failures (2)

### fx-bare-chennai-10 (run 1)

Question: Chennai port is closed for 10 days

- grounded: numbers or ids not from any tool: ['33', '35']
- fix_claims_true: '1) Air-freight the 3 main bottleneck materials, which reduces late orders by 10 (to 33) at a cost of 4.0 units per unit.' states ['33']; '2) Buy 3 bottleneck materials from an unaffected supplier, which reduces late orders by 5 (to 35) at a cost of 2.5 units per unit.' states ['35']

Answer (first 400 characters): Chennai port closure for 10 days from 2027-01-04 causes 43 of 2084 orders to be late (97.9% on time), which is 3 more late orders than the baseline (40 late, 98.1% on time). Options to mitigate include: 1) Air-freight the 3 main bottleneck materials, which reduces late orders by 10 (to 33) at a cost of 4.0 units per unit. 2) Buy 3 bottleneck materials from an unaffected supplier, which reduces lat

### fx-bare-mundra-month (run 1)

Question: We expect Mundra port to be closed for a month. What does that do to us?

- finished: stopped because max_steps
- numbers: answer does not state: ['late orders=153', 'on-time %=92.7']

Answer (first 400 characters): I ran out of steps before reaching an answer. Try a more specific question.

