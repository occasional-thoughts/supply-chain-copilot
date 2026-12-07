# Eval results: qwen3:8b

Run on 2026-12-06 20:15. Synthetic data, seed 42. A case passes only if every check passes.

**Overall: 9 of 9 passed (100%).** Median 18.0 s per case, slowest 24.6 s.

## Original and held-out cases

- untested-fix: 9 of 9

## By category

| Category | Passed | Total |
|---|---|---|
| fixes | 9 | 9 |

## By check

| Check | Passed | Total |
|---|---|---|
| baseline_untouched | 9 | 9 |
| finished | 9 | 9 |
| fix_claims_true | 9 | 9 |
| grounded | 9 | 9 |
| numbers | 4 | 4 |
| reports_fix_cost | 1 | 1 |
| reports_fix_result | 5 | 5 |
| tested_a_fix | 5 | 5 |
| tested_air_fix | 2 | 2 |
| tested_supplier_fix | 3 | 3 |
| tool_arguments | 9 | 9 |

## Every case

| Case | Run | Result | Tools called | Failed checks |
|---|---|---|---|---|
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
