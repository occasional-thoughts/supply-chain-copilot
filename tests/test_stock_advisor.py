"""Tests for the stock advisor and its assistant tool (V3). The portfolio is made up; no data folder is needed."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from copilot.agent import Agent, ScriptedLLM, ToolError, Toolbox
from copilot.agent.prompt import FINAL, system_prompt
from copilot.agent.request_check import NeedsClarification, check_stock_request, stated_percents
from copilot.data import generate_dataset
from copilot.inventory.advisor import StockAdvisor
from copilot.inventory.budget_env import EPISODE_DAYS, reference_commitment
from copilot.inventory.leadtimes import RatioPools
from copilot.inventory.portfolio import Heuristic, Portfolio
from copilot.inventory.sim import HISTORY_DAYS, Costs
from copilot.scenarios import ScenarioStore

START = HISTORY_DAYS


def make_advisor() -> StockAdvisor:
    rng = np.random.default_rng(3)
    n = 6
    port = Portfolio([f"I{i}" for i in range(n)], rng.uniform(2, 9, n), rng.choice([7, 14, 21], n),
                     rng.poisson(rng.uniform(2, 9, (n, 1)), (n, START + EPISODE_DAYS + 5)).astype(float))
    pools = RatioPools(np.array([0.8, 1.0, 1.0, 1.3, 2.0]), np.array([1.5, 2.0, 2.5, 3.0]), ("a", "b"), {})
    normal = pools.sample(np.random.default_rng(1), "normal", (8, n, EPISODE_DAYS))
    ref = reference_commitment(port, START, EPISODE_DAYS, normal, Costs())
    tuned = {0.5: Heuristic(0.3, 0.4, "urgent", 0), 0.7: Heuristic(0.3, 0.7, "proportional", 0), 0.9: Heuristic(0.6, 0.7, "proportional", 0)}
    return StockAdvisor(port, ref, pools, tuned, Costs(), draws=8, start=START)


@pytest.fixture(scope="module")
def advisor():
    return make_advisor()


@pytest.fixture
def store():
    return ScenarioStore(copy.deepcopy(generate_dataset(seed=42)))


# ---- the advisor ------------------------------------------------------------------------------------------------------


def test_the_same_question_gives_the_same_advice(advisor):
    assert advisor.advise(70, 14, 28, 14) == advisor.advise(70, 14, 28, 14)


def test_the_costs_in_the_advice_add_up(advisor):
    for side in (advisor.advise(70)["recommended_policy"]["results"], advisor.advise(70)["simple_rule"]["results"]):
        parts = side["holding_cost"] + side["ordering_cost"] + side["lateness_cost"]
        assert abs(parts - side["total_cost"]) <= 2  # each part is rounded on its own


def test_the_money_limit_picks_the_nearest_tuned_formula_and_says_so(advisor):
    assert advisor.advise(55)["recommended_policy"]["tuned_for_limit_percent"] == 50
    assert advisor.advise(80)["recommended_policy"]["tuned_for_limit_percent"] in (70, 90)
    assert advisor.advise(100)["recommended_policy"]["tuned_for_limit_percent"] == 90


def test_a_slowdown_makes_the_simple_rule_cost_more(advisor):
    calm = advisor.advise(70)["simple_rule"]["results"]["total_cost"]
    slow = advisor.advise(70, 28, 56, 0)["simple_rule"]["results"]["total_cost"]
    assert slow > calm


def test_the_advice_states_what_it_is_and_what_the_costs_are(advisor):
    out = advisor.advise(70)
    assert "10 sample products" in out["advice_note"] and "made-up" in out["cost_note"] and out["slowdown"] is None


@pytest.mark.parametrize("args", [(29,), (101,), (70, 43, 10, 0), (70, 10, 0, 0), (70, 10, 100, 100), (70, 10, 10, -1)])
def test_impossible_requests_are_refused(advisor, args):
    with pytest.raises(ValueError):
        advisor.advise(*args)


# ---- the request check: the numbers must come from the question ----------------------------------------------------------------


def test_percentages_are_read_from_the_question():
    assert stated_percents("cap it at 70% and cut 12.5 percent or 30 per cent") == {70.0, 12.5, 30.0}


def test_no_money_limit_in_the_question_means_the_planner_is_asked():
    with pytest.raises(NeedsClarification):
        check_stock_request("Deliveries are 14 days late for 4 weeks. What do I order?", 70, 14, 28, 0)


def test_a_money_limit_the_question_did_not_give_is_refused():
    with pytest.raises(ValueError, match="does not match"):
        check_stock_request("Stock money is capped at 70%.", 50, 0, 0, 0)


@pytest.mark.parametrize("text,limit", [
    ("Finance cut stock money by 30%.", 70), ("Reduce the stock budget by 30 percent.", 70), ("We got a 30% cut in stock money.", 70),
    ("Stock money is capped at 70%.", 70), ("We can only tie up 50% of the usual money.", 50), ("Stock money is 30% lower than usual.", 70),
])
def test_a_cut_means_100_minus_the_cut_and_a_cap_means_the_number(text, limit):
    check_stock_request(text, limit, 0, 0, 0)
    with pytest.raises(ValueError, match="does not match"):
        check_stock_request(text, 100 - limit if limit != 50 else 30, 0, 0, 0)


def test_a_port_closure_is_not_a_delivery_delay():
    q = "Stock money is capped at 90% and the Chennai port closes for 20 days."
    with pytest.raises(ValueError, match="not a delivery delay"):
        check_stock_request(q, 90, 20, 20, 0)
    check_stock_request(q, 90, 0, 0, 0)


def test_delay_days_must_be_stated_and_a_missing_length_is_asked_for():
    q = "Stock money is capped at 70% and deliveries are 14 days late."
    check_stock_request(q + " For 4 weeks.", 70, 14, 28, 0)
    with pytest.raises(ValueError, match="extra_delivery_days=9"):
        check_stock_request(q, 70, 9, 14, 0)
    with pytest.raises(NeedsClarification):
        check_stock_request(q, 70, 14, 30, 0)


# ---- the tool inside the assistant ----------------------------------------------------------------------------------------


def test_the_tool_is_offered_only_when_there_is_an_advisor(store, advisor):
    assert "advise_stock_plan" not in {s.name for s in Toolbox(store).specs}
    box = Toolbox(store, advisor=advisor)
    assert "advise_stock_plan" in {s.name for s in box.specs}
    assert "advise_stock_plan" in system_prompt(box.specs, "2026-01-01") and "advise_stock_plan" not in system_prompt(Toolbox(store).specs, "2026-01-01")


def test_the_tool_changes_nothing_and_creates_no_scenario(store, advisor):
    box = Toolbox(store, advisor=advisor)
    box.question = "Finance caps stock money at 70%."
    out = box.call("advise_stock_plan", {"money_limit_percent": 70})
    assert out["limit_percent"] == 70 and box.created == [] and store.baseline_version == 1
    assert not [s for s in box.specs if s.name == "advise_stock_plan" and s.writes]


def test_the_tool_refuses_a_limit_the_planner_never_gave(store, advisor):
    box = Toolbox(store, advisor=advisor)
    box.question = "Finance caps stock money at 70%."
    with pytest.raises(ToolError, match="does not match the question"):
        box.call("advise_stock_plan", {"money_limit_percent": 40})
    with pytest.raises(ToolError):
        box.call("advise_stock_plan", {"money_limit_percent": 70, "unknown": 1})  # extra arguments are refused


QUESTION = "Finance caps our stock money at 70% of normal and deliveries run 14 days late for 4 weeks. What should we order?"


def test_a_full_run_answers_from_the_tool_and_every_number_is_grounded(store, advisor):
    box = Toolbox(store, advisor=advisor)
    head = advisor.advise(70, 14, 28, 0)
    llm = ScriptedLLM([
        {"action": "advise_stock_plan", "arguments": {"money_limit_percent": 70, "extra_delivery_days": 14, "slowdown_length_days": 28}},
        {"action": FINAL, "answer": f"{head['headline']} This is a sample of 10 products with made-up costs; a person decides."},
    ])
    result = Agent(llm, box).run(QUESTION)
    assert result.ok and result.tool_calls == ["advise_stock_plan"] and result.ungrounded == []
    assert result.scenarios_created == []
    assert [s.tool for s in result.sources] == ["advise_stock_plan"]


def test_an_invented_cost_in_the_answer_is_caught(store, advisor):
    box = Toolbox(store, advisor=advisor)
    real = advisor.advise(70, 14, 28, 0)["recommended_policy"]["results"]["total_cost"]
    llm = ScriptedLLM([
        {"action": "advise_stock_plan", "arguments": {"money_limit_percent": 70, "extra_delivery_days": 14, "slowdown_length_days": 28}},
        {"action": FINAL, "answer": "The recommended policy costs 98765 made-up units."},   # invented
        {"action": FINAL, "answer": f"The recommended policy costs {real} made-up units."},  # corrected
    ])
    result = Agent(llm, box).run(QUESTION)
    assert result.ungrounded == [] and str(real) in result.answer and "98765" not in result.answer


def test_a_question_without_a_money_limit_gets_a_question_back(store, advisor):
    llm = ScriptedLLM([{"action": "advise_stock_plan", "arguments": {"money_limit_percent": 70}}])
    result = Agent(llm, Toolbox(store, advisor=advisor)).run("Deliveries run late, what should we order?")
    assert "limit on money tied up" in result.answer


def test_stock_advice_and_a_port_scenario_in_one_answer_get_a_fixed_note_that_they_are_separate(store, advisor):
    q = "Stock money is capped at 90% and the Chennai port closes for 20 days. What happens?"
    llm = ScriptedLLM([
        {"action": "advise_stock_plan", "arguments": {"money_limit_percent": 90}},
        {"action": "simulate_port_closure", "arguments": {"port": "Chennai", "days": 20}},
        {"action": FINAL, "answer": "Both are simulated."},
    ])
    result = Agent(llm, Toolbox(store, advisor=advisor)).run(q)
    assert "separate simulations" in result.answer
    only_stock = Agent(ScriptedLLM([{"action": "advise_stock_plan", "arguments": {"money_limit_percent": 70}}, {"action": FINAL, "answer": "Done."}]), Toolbox(store, advisor=advisor)).run("Cap stock money at 70%.")
    assert "separate simulations" not in only_stock.answer
