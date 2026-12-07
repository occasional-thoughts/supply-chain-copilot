# Eval results: qwen3:8b

Run on 2026-12-06 21:11. Synthetic data, seed 42. A case passes only if every check passes.

**Overall: 14 of 14 passed (100%).** Median 18.0 s per case, slowest 33.4 s.

## Original and held-out cases

- original: 3 of 3
- heldout: 2 of 2
- untested-fix: 9 of 9

## By category

| Category | Passed | Total |
|---|---|---|
| fixes | 14 | 14 |

## By check

| Check | Passed | Total |
|---|---|---|
| answer_says | 1 | 1 |
| baseline_untouched | 14 | 14 |
| called_propose_fixes | 4 | 4 |
| called_try_fix | 5 | 5 |
| finished | 14 | 14 |
| fix_claims_true | 9 | 9 |
| grounded | 14 | 14 |
| numbers | 6 | 6 |
| reports_fix_cost | 4 | 4 |
| reports_fix_result | 10 | 10 |
| tested_a_fix | 10 | 10 |
| tested_air_fix | 2 | 2 |
| tested_supplier_fix | 3 | 3 |
| tool_arguments | 14 | 14 |

## Every case

| Case | Run | Result | Tools called | Failed checks |
|---|---|---|---|---|
| fixes-chennai-what-to-do | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix, compare_scenarios |  |
| fixes-shanghai-cheapest | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix |  |
| fixes-chennai-air | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, compare_scenarios |  |
| held-fixes-mumbai-30 | 1 | PASS | get_baseline_summary, simulate_port_closure, propose_fixes, try_fix, try_fix, compare_scenarios |  |
| held-fixes-shanghai-45 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix |  |
| fx-bare-chennai-10 | 1 | PASS | simulate_port_closure |  |
| fx-bare-mumbai-15 | 1 | PASS | simulate_port_closure |  |
| fx-bare-mundra-month | 1 | PASS | simulate_port_closure |  |
| fx-bare-shenzhen-30 | 1 | PASS | simulate_port_closure |  |
| fx-air-only-chennai-15 | 1 | PASS | get_baseline_summary, simulate_port_closure, propose_fixes, try_fix, compare_scenarios |  |
| fx-supplier-only-chennai-10 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, compare_scenarios |  |
| fx-both-mumbai-20 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix |  |
| fx-supplier-colombo-40 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix, compare_scenarios |  |
| fx-recommend-mundra-30 | 1 | PASS | simulate_port_closure, propose_fixes, try_fix, try_fix |  |

## Failures (0)

None in this run.
