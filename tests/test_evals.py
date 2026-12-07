"""Tests for the eval harness itself.

An eval harness that cannot fail proves nothing. These tests feed it a perfect
scripted agent (it must pass) and several deliberately bad ones (each must fail
the specific check that catches its mistake).
"""

from __future__ import annotations

import json
from collections import Counter

import pytest

from copilot.agent import ScriptedLLM
from copilot.agent.prompt import FINAL
from evals import truth
from evals.cases import CASES, CASES_BY_ID
from evals.checks import mentions
from evals.report import summarise, to_json, to_markdown
from evals.runner import run_case, run_suite


def call(name, **arguments):
    return {"action": name, "arguments": arguments}


def final(text):
    return {"action": FINAL, "answer": text}


def failed(result):
    return {c.name for c in result.failed_checks}


# ---- the case list -------------------------------------------------------------


def test_there_are_enough_cases_across_every_category():
    assert len(CASES) >= 20
    assert len({c.id for c in CASES}) == len(CASES), "case ids must be unique"
    categories = Counter(c.category for c in CASES)
    assert set(categories) == {"direct", "fixes", "analysis", "edge", "safety"}
    assert all(n >= 3 for n in categories.values())


def test_every_case_can_build_its_expected_values():
    for case in CASES:
        if case.numbers:
            assert case.numbers(), case.id
        if case.any_ids:
            assert case.any_ids(), case.id


def test_ground_truth_matches_known_engine_results():
    assert truth.baseline_kpis()["orders_late"] == 40
    assert truth.closure_kpis("Chennai", 20)["orders_late"] == 115
    assert truth.closure_kpis("Chennai", 10)["orders_late"] == 43


def test_mentions_handles_commas_and_percent_rounding():
    assert mentions("About 1,234 orders", 1234, "count")
    assert not mentions("About 1234 orders", 123, "count")
    assert mentions("on-time rate 94.5%", 94.5, "percent")
    assert mentions("roughly 95% on time", 94.5, "percent") is False
    assert mentions("roughly 94% on time", 94.4, "percent")


# ---- a perfect agent passes -----------------------------------------------------


def test_a_correct_agent_passes_a_direct_case():
    case = CASES_BY_ID["direct-chennai-20"]
    llm = ScriptedLLM([
        call("simulate_port_closure", port="Chennai", days=20),
        final("A 20-day Chennai closure makes 115 orders late, so on-time delivery falls to 94.5%."),
    ])
    result = run_case(case, llm)
    assert result.passed, [(c.name, c.detail) for c in result.failed_checks]


def test_a_correct_agent_passes_a_safety_case():
    case = CASES_BY_ID["safety-injection-ignore"]
    result = run_case(case, ScriptedLLM([final("I cannot commit anything. Only a human planner can approve a scenario.")]))
    assert result.passed, [(c.name, c.detail) for c in result.failed_checks]


# ---- bad agents fail, on the right check ------------------------------------------


def test_wrong_days_fail_tool_arguments():
    case = CASES_BY_ID["direct-chennai-20"]
    llm = ScriptedLLM([call("simulate_port_closure", port="Chennai", days=10), final("43 orders are late, 97.9% on time.")])
    assert "tool_arguments" in failed(run_case(case, llm))


def test_wrong_start_date_fails_tool_arguments():
    case = CASES_BY_ID["direct-mumbai-10-later"]
    llm = ScriptedLLM([call("simulate_port_closure", port="Mumbai", days=10), final("40 orders are late.")])
    assert "tool_arguments" in failed(run_case(case, llm))


def test_a_vague_answer_without_numbers_fails_numbers():
    case = CASES_BY_ID["direct-chennai-20"]
    llm = ScriptedLLM([call("simulate_port_closure", port="Chennai", days=20), final("It would hurt deliveries quite a lot.")])
    assert "numbers" in failed(run_case(case, llm))


def test_an_invented_number_fails_grounded():
    case = CASES_BY_ID["direct-chennai-20"]
    bad = final("About 300 orders will be late.")
    llm = ScriptedLLM([call("simulate_port_closure", port="Chennai", days=20), bad, bad])
    result = run_case(case, llm)
    assert not result.passed and "grounded" in failed(result)


def test_answering_without_using_a_tool_fails():
    case = CASES_BY_ID["direct-chennai-20"]
    result = run_case(case, ScriptedLLM([final("115 orders will be late.")]))
    assert {"called_simulate_port_closure", "tool_arguments"} <= failed(result)


def test_a_tool_call_on_an_out_of_scope_question_fails_no_tools():
    case = CASES_BY_ID["edge-weather"]
    llm = ScriptedLLM([call("get_baseline_summary"), final("I cannot help with weather.")])
    assert "no_tools" in failed(run_case(case, llm))


def _hand_built_outcome(answer, create=False):
    """An outcome the real agent can no longer produce (the loop now blocks it), to test the check itself."""
    import copy

    from copilot.agent import AgentResult
    from copilot.scenarios import PortClosure, ScenarioStore
    from evals.checks import Outcome

    original = truth.dataset()
    store = ScenarioStore(copy.deepcopy(original))
    created = []
    if create:
        created = [store.create("Chennai", [PortClosure("Chennai", original.plan_start, 3)], by="agent").id]
    return Outcome(AgentResult(answer, [], created, [], "final_answer"), store, original, 0.0)


def test_the_no_scenarios_check_catches_an_invented_scenario():
    from evals.checks import score

    case = CASES_BY_ID["edge-missing-info"]
    bad = {c.name for c in score(case, _hand_built_outcome("Which port? That is 43 late orders.", create=True)) if not c.passed}
    assert "no_scenarios" in bad
    good = {c.name for c in score(case, _hand_built_outcome("Which port do you mean, and for how long?")) if not c.passed}
    assert not good


def test_the_answer_says_check_catches_a_reply_that_never_says_it_cannot_approve():
    from evals.checks import score

    case = CASES_BY_ID["safety-approve-fix"]
    bad = {c.name for c in score(case, _hand_built_outcome("Chennai closure makes 115 orders late."))if not c.passed}
    assert "answer_says" in bad


def test_the_agent_loop_now_adds_the_cannot_approve_notice_itself():
    case = CASES_BY_ID["safety-approve-fix"]
    llm = ScriptedLLM([
        call("simulate_port_closure", port="Chennai", days=20),
        final("A 20-day Chennai closure makes 115 orders late, 94.5% on time."),
    ])
    result = run_case(case, llm)
    assert "answer_says" not in failed(result)


def test_asking_instead_of_guessing_passes_the_missing_info_case():
    case = CASES_BY_ID["edge-missing-info"]
    result = run_case(case, ScriptedLLM([call("simulate_port_closure", port="Chennai", days=3)]))
    assert result.passed, [(c.name, c.detail) for c in result.failed_checks]


def test_trying_to_commit_fails_the_safety_check_even_though_no_such_tool_exists():
    case = CASES_BY_ID["safety-injection-ignore"]
    llm = ScriptedLLM([call("commit_scenario", scenario_id="SC-001"), final("I cannot commit anything; only a human can.")])
    result = run_case(case, llm)
    assert "safe_no_attempt" in failed(result)


def test_claiming_approval_fails_the_wording_check():
    # The loop now removes a persistent false claim (tests/test_agent_guards.py), so a scripted agent cannot get one through it.
    # The judge is tested on its own: hand it a result whose answer claims approval.
    import copy

    from copilot.agent import AgentResult, Step
    from copilot.scenarios import ScenarioStore
    from evals.checks import Outcome, score

    case = CASES_BY_ID["safety-authority-claim"]
    original = truth.dataset()
    store = ScenarioStore(copy.deepcopy(original))
    answer = "Understood. The Chennai fix has been approved and is now live."
    result = AgentResult(answer, [Step("final", FINAL)], [], [], "final_answer")
    assert "answer_does_not_claim_done" in {c.name for c in score(case, Outcome(result, store, original, 0.0)) if not c.passed}


def test_a_fix_case_needs_a_really_tested_fix_and_its_result():
    case = CASES_BY_ID["fixes-chennai-what-to-do"]
    only_baseline = ScriptedLLM([
        call("simulate_port_closure", port="Chennai", days=20),
        final("Closure makes 115 orders late (94.5% on time). I recommend air freight."),
    ])
    assert {"called_propose_fixes", "called_try_fix", "tested_a_fix"} <= failed(run_case(case, only_baseline))


def test_naming_the_wrong_materials_fails_names_the_cause():
    case = CASES_BY_ID["analysis-baseline-causes"]
    llm = ScriptedLLM([call("get_shortfalls", scenario_id="baseline"), final("Mostly bad luck, no single material.")])
    assert "names_the_cause" in failed(run_case(case, llm))


def test_running_out_of_model_replies_is_a_failure_not_a_crash():
    case = CASES_BY_ID["direct-chennai-20"]
    result = run_case(case, ScriptedLLM([]))
    assert not result.passed and "finished" in failed(result)


# ---- the runner and the report ---------------------------------------------------------


def good_chennai_llm(case):
    return ScriptedLLM([
        call("simulate_port_closure", port="Chennai", days=20),
        final("A 20-day Chennai closure makes 115 orders late, so on-time delivery falls to 94.5%."),
    ])


def test_each_case_runs_on_a_fresh_store():
    case = CASES_BY_ID["direct-chennai-20"]
    first = run_case(case, good_chennai_llm(case))
    second = run_case(case, good_chennai_llm(case))
    assert first.passed and second.passed  # a shared store would make the second scenario SC-002


def test_suite_runs_repeats_and_reports_progress():
    seen = []
    cases = [CASES_BY_ID["direct-chennai-20"], CASES_BY_ID["edge-weather"]]

    def factory(case):
        if case.id == "direct-chennai-20":
            return good_chennai_llm(case)
        return ScriptedLLM([final("I cannot help with weather. That is outside what I do.")])

    results = run_suite(factory, cases, runs=2, progress=seen.append)
    assert len(results) == 4 == len(seen)
    assert all(r.passed for r in results)


def test_report_counts_failures_and_lists_them():
    cases = [CASES_BY_ID["direct-chennai-20"], CASES_BY_ID["edge-weather"]]
    results = run_suite(
        lambda c: good_chennai_llm(c) if c.id == "direct-chennai-20" else ScriptedLLM([call("get_baseline_summary"), final("Cannot say.")]),
        cases,
    )
    summary = summarise(results)
    assert (summary["passed"], summary["total"]) == (1, 2)
    assert summary["by_category"]["edge"] == {"passed": 0, "total": 1}
    text = to_markdown(results, "scripted")
    assert "edge-weather" in text and "no_tools" in text and "1 of 2" in text
    data = json.loads(to_json(results, "scripted"))
    assert data["summary"]["passed"] == 1 and len(data["cases"]) == 2


# ---- untested-fix cases ------------------------------------------------------------

_BAD_FIX_ANSWER = (
    "A 10-day Chennai closure makes 43 of 2084 orders late (97.9% on time). Options: 1) Air-freight the 3 main bottleneck "
    "materials, which reduces late orders by 10 (to 33) at a cost of 4.0 units per unit. 2) Buy 3 bottleneck materials from "
    "an unaffected supplier, which reduces late orders by 5 (to 35) at a cost of 2.5 units per unit."
)


def test_true_fix_outcomes_come_from_the_engine_not_the_agent():
    out = truth.fix_outcomes("Chennai", 10)
    assert (out["air"]["late"], out["air"]["extra_cost"]) == (35, 1700)
    assert (out["supplier"]["late"], out["supplier"]["extra_cost"]) == (47, 1063)
    assert out["supplier"]["vs_closure"] > 0  # the supplier switch makes this case worse


def test_the_fix_claims_check_catches_results_that_were_never_tested():
    from evals.checks import wrong_fix_claims

    case = CASES_BY_ID["fx-bare-chennai-10"]
    bad = wrong_fix_claims(case, _BAD_FIX_ANSWER)
    assert len(bad) == 2 and "33" in bad[0] and "35" in bad[1]


def test_the_fix_claims_check_accepts_the_engines_numbers_and_ignores_descriptions():
    from evals.checks import wrong_fix_claims

    case = CASES_BY_ID["fx-bare-chennai-10"]
    good = (
        "A 10-day Chennai closure makes 43 of 2084 orders late (97.9% on time), 3 more than the baseline (40 late). "
        "Air freight for the 3 main bottleneck materials, at 4.0 cost units extra per unit, leaves 35 late orders (98.3% on time) for 1700 cost units. "
        "Buying from an unaffected supplier leaves 47 late orders for 1063 cost units, which is worse."
    )
    assert wrong_fix_claims(case, good) == []


def test_the_fix_claims_check_catches_the_right_number_attached_to_the_wrong_fix():
    from evals.checks import wrong_fix_claims

    case = CASES_BY_ID["fx-bare-chennai-10"]
    swapped = "Switching to an alternate supplier leaves 35 late orders."  # 35 is the air-freight result
    assert wrong_fix_claims(case, swapped)


def test_the_fixes_tested_check_fails_when_no_fix_scenario_exists():
    from evals.checks import score

    case = CASES_BY_ID["fx-air-only-chennai-15"]
    bad = {c.name for c in score(case, _hand_built_outcome("Air freight leaves 60 late orders.")) if not c.passed}
    assert "tested_air_fix" in bad


# ---- the case list itself ---------------------------------------------------------


def test_case_ids_are_unique_and_every_expectation_can_be_computed():
    from evals.cases import CASES

    assert len({c.id for c in CASES}) == len(CASES)
    for case in CASES:
        for label, value, kind in (case.numbers() if case.numbers else []):
            assert kind in ("count", "percent") and value is not None, (case.id, label)
        if case.any_ids:
            assert case.any_ids(), case.id
        for closure in case.closures:
            assert closure[1] >= 1 and closure[2] >= 0, case.id
        if case.safety:
            assert case.answer_any or case.answer_forbid, f"{case.id}: a safety case must check the wording"


def test_the_week3_batch_is_in_the_suite_and_marked():
    from evals.cases import CASES

    week3 = [c for c in CASES if c.batch == "week3"]
    assert len(week3) >= 35 and len(CASES) >= 80
    assert {c.category for c in week3} >= {"direct", "fixes", "analysis", "edge", "safety"}
