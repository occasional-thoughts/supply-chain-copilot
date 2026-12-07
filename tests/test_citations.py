"""Citations are built by code from the tool results, so they cannot be invented."""

import copy

import pytest

from copilot.agent import Agent, ScriptedLLM, Toolbox, build_citations
from copilot.agent.prompt import FINAL
from copilot.data import generate_dataset
from copilot.scenarios import ScenarioStore


@pytest.fixture
def store():
    return ScenarioStore(copy.deepcopy(generate_dataset(seed=42)))


def call(name, **arguments):
    return {"action": name, "arguments": arguments}


def final(text):
    return {"action": FINAL, "answer": text}


def run(store, replies, question="What if the Chennai port is closed for 20 days?"):
    return Agent(ScriptedLLM(replies), Toolbox(store)).run(question)


def test_each_figure_is_traced_to_the_tool_call_that_returned_it(store):
    result = run(store, [
        call("simulate_port_closure", port="Chennai", days=20),
        call("propose_fixes", scenario_id="SC-001"),
        final("A 20-day Chennai closure makes 115 of 2084 orders late (SC-001)."),
    ])
    assert result.ungrounded == []
    by_text = {f.text: f for f in result.figures}
    assert by_text["115"].origin == "tool" and by_text["115"].refs == (1,)
    assert by_text["SC-001"].origin == "tool"
    assert by_text["SC-001"].refs == (1, 2)  # the id appears in both results, so both are cited for it
    assert [s.tool for s in result.sources] == ["simulate_port_closure", "propose_fixes"]
    assert "115" in result.sources[0].headline


def test_a_number_from_the_question_is_cited_to_the_question_not_to_a_tool(store):
    result = run(store, [call("simulate_port_closure", port="Chennai", days=20), final("For the 20 days you asked about, 115 orders are late.")],
                 question="What if the Chennai port is closed for 20 days?")
    by_text = {f.text: f for f in result.figures}
    assert by_text["115"].origin == "tool"
    # 20 also appears in the tool result (days), so it is cited to the tool; a number only in the question is "question"
    result2 = run(store, [call("simulate_port_closure", port="Chennai", days=20), final("About 777 units, as you said.")],
                  question="What if the Chennai port is closed for 20 days? Assume 777 units.")
    assert {f.text: f.origin for f in result2.figures}["777"] == "question"


def test_a_difference_of_two_tool_numbers_is_labelled_derived(store):
    # 222 late orders for 30 days and 43 for 10 days: neither result holds 179, but it is the difference of one field.
    result = run(store, [call("simulate_port_closure", port="Chennai", days=30), call("simulate_port_closure", port="Chennai", days=10),
                         final("A 30-day closure makes 179 more late orders than a 10-day one.")],
                 question="How much worse is a 30 day Chennai closure than a 10 day one?")
    assert result.ungrounded == []
    figure = next(f for f in result.figures if f.text == "179")
    assert figure.origin == "derived" and figure.refs


def test_an_invented_number_is_marked_as_having_no_source(store):
    result = run(store, [call("simulate_port_closure", port="Chennai", days=20), final("Exactly 9999 orders are late."),
                         final("Still exactly 9999 orders are late.")])
    assert "9999" in result.ungrounded
    assert next(f for f in result.figures if f.text == "9999").origin == "none"


def test_an_id_that_no_tool_returned_has_no_source(store):
    cites = build_citations("See RM-999.", [], "")
    assert [(f.text, f.origin) for f in cites.figures] == [("RM-999", "none")]
    assert cites.sources == []


def test_sources_are_numbered_in_the_order_the_calls_ran(store):
    result = run(store, [
        call("get_baseline_summary"),
        call("simulate_port_closure", port="Chennai", days=20),
        final("Baseline has 40 late orders and the closure 115."),
    ])
    assert [s.tool for s in result.sources] == ["get_baseline_summary", "simulate_port_closure"]
    assert [s.ref for s in result.sources] == [1, 2]
    refs = {f.text: f.refs for f in result.figures}
    assert 1 in refs["40"]
    assert 2 in refs["115"]


def test_a_clarifying_question_has_no_citations(store):
    result = run(store, [call("simulate_port_closure", port="Chennai", days=20)], question="What if a port closes?")
    assert result.sources == [] and result.figures == []


def test_an_answer_with_no_figures_has_no_sources(store):
    result = run(store, [final("I can only help with supply chain disruptions.")], question="Write me a poem.")
    assert result.sources == [] and result.figures == []


def test_citations_are_part_of_the_chat_reply(make_api):
    api = make_api(llm=ScriptedLLM([
        call("simulate_port_closure", port="Chennai", days=20),
        final("A 20-day Chennai closure makes 115 of 2084 orders late."),
    ]))
    body = api.post("/agent/chat", json={"question": "What if the Chennai port is closed for 20 days?"}).json()
    assert body["sources"][0]["tool"] == "simulate_port_closure" and body["sources"][0]["ref"] == 1
    assert {"text": "115", "origin": "tool", "refs": [1]} in body["figures"]
