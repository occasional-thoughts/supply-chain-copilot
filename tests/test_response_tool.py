"""The assistant's find_best_response tool: the search, run for a planner, with every input checked against the question."""

import copy

import pytest

from copilot.agent import Agent, ScriptedLLM, ToolError, Toolbox
from copilot.agent.prompt import FINAL, system_prompt
from copilot.agent.request_check import check_response_request, stated_numbers
from copilot.data import generate_dataset
from copilot.scenarios import ScenarioStore


@pytest.fixture(scope="module")
def raw():
    return generate_dataset(seed=42)


@pytest.fixture
def store(raw):
    return ScenarioStore(copy.deepcopy(raw))


Q = "Chennai closes for 20 days. What is the cheapest response that keeps us at 96% on time?"


# ---- the request check (fast) ---------------------------------------------------------------------------------------------


def test_numbers_are_read_from_the_question():
    assert {96.0, 20.0, 20000.0, 97.5} <= stated_numbers("Chennai 20 days, 96% on time, under 20,000, or 97.5 at least")


def test_a_target_or_cost_cap_the_planner_never_wrote_is_refused():
    check_response_request(Q, 96.0, None)
    check_response_request(Q, None, None)
    with pytest.raises(ValueError, match="min_on_time_percent=99"):
        check_response_request(Q, 99.0, None)
    with pytest.raises(ValueError, match="max_cost=5000"):
        check_response_request(Q, None, 5000.0)


def test_the_tool_is_offered_and_explained_in_the_prompt(store):
    box = Toolbox(store)
    spec = next(s for s in box.specs if s.name == "find_best_response")
    assert spec.writes  # it creates a scenario, so it counts against the scenario limit and is logged
    assert "find_best_response" in system_prompt(box.specs, "2027-01-04") and "ONCE" in system_prompt(box.specs, "2027-01-04")
    assert not [s for s in box.specs if "commit" in s.name or "approve" in s.name]  # still nothing that decides


# ---- what it refuses -------------------------------------------------------------------------------------------------------


def test_it_needs_a_disruption_the_assistant_created(store):
    box = Toolbox(store)
    box.question = Q
    with pytest.raises(ToolError, match="disruption scenario you created"):
        box.call("find_best_response", {"scenario_id": "baseline"})
    other = store.create("not mine", [])
    with pytest.raises(ToolError, match="disruption scenario you created"):
        box.call("find_best_response", {"scenario_id": other.id})
    with pytest.raises(ToolError):
        box.call("find_best_response", {"scenario_id": "SC-999"})


def test_it_refuses_a_target_the_planner_never_gave(store):
    box = Toolbox(store)
    box.question = Q
    sid = box.call("simulate_port_closure", {"port": "Chennai", "days": 20})["scenario_id"]
    with pytest.raises(ToolError, match="not a number in the planner's question"):
        box.call("find_best_response", {"scenario_id": sid, "min_on_time_percent": 99})
    assert box.created == [sid]


def test_a_closure_that_changes_nothing_has_nothing_to_fix_and_creates_no_scenario(store):
    box = Toolbox(store)
    box.question = "Shanghai closes for 14 days. What is the best response?"
    sid = box.call("simulate_port_closure", {"port": "Shanghai", "days": 14})["scenario_id"]
    out = box.call("find_best_response", {"scenario_id": sid})
    assert out["fixes"] == [] and "nothing to fix" in out["headline"] and box.created == [sid]


def test_a_fix_scenario_is_not_a_disruption(store):
    box = Toolbox(store)
    box.question = "Chennai closes for 20 days. Try the fixes."
    sid = box.call("simulate_port_closure", {"port": "Chennai", "days": 20})["scenario_id"]
    box.call("propose_fixes", {"scenario_id": sid})
    fix_id = box.call("try_fix", {"scenario_id": sid, "fix_number": 2})["scenario_id"]
    with pytest.raises(ToolError, match="disruption scenario you created"):
        box.call("find_best_response", {"scenario_id": fix_id})


# ---- a full run (about 15 seconds: it runs the real search) ----------------------------------------------------------------


def test_a_full_run_answers_from_the_tool_and_nothing_is_committed(store):
    box = Toolbox(store)
    seen = {}

    class Script(ScriptedLLM):
        def chat(self, messages, schema):  # build the final answer from the tool result the loop just showed the model
            if len(self.calls) == 2:
                seen["headline"] = next(line for line in messages[-1]["content"].split('"') if "recommended response" in line)
                self._replies.append({"action": FINAL, "answer": seen["headline"] + " This is a search that does not prove the cheapest answer; a person decides."})
            return super().chat(messages, schema)

    llm = Script([
        {"action": "simulate_port_closure", "arguments": {"port": "Chennai", "days": 20}},
        {"action": "find_best_response", "arguments": {"scenario_id": "SC-001", "min_on_time_percent": 96}},
    ])
    result = Agent(llm, box).run(Q)
    assert result.ok and result.tool_calls == ["simulate_port_closure", "find_best_response"], result.answer
    assert result.ungrounded == [] and result.scenarios_created == ["SC-001", "SC-002"]
    assert store.baseline_version == 1 and store.get("SC-002").status == "draft" and store.get("SC-002").parent_id == "SC-001"
    out = next(s.result for s in result.steps if s.action == "find_best_response")
    assert out["target_on_time_percent"] == 96 and out["target_reached"] and out["kpis"]["on_time_percent"] >= 96
    assert out["fixes"] and len(out["fixes"]) == len(store.get("SC-002").changes)
    assert "does not prove" in out["search_note"]
