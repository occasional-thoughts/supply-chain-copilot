"""Tests for the assistant endpoint (/agent/chat) and the static web UI."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from copilot.agent import ScriptedLLM
from copilot.agent.prompt import FINAL

from .conftest import auth

UI_DIR = Path(__file__).resolve().parent.parent / "src" / "copilot" / "ui"


def call(name, **arguments):
    return {"action": name, "arguments": arguments}


def final(text):
    return {"action": FINAL, "answer": text}


def chennai_20():
    return [
        call("simulate_port_closure", port="Chennai", days=20),
        final("A 20-day Chennai closure makes 115 of 2084 orders late, 94.5% on time. That is 75 more than the baseline."),
    ]


QUESTION = {"question": "What if the Chennai port is closed for 20 days?"}


# ---- /agent/chat -----------------------------------------------------------------


def test_chat_needs_a_login_and_the_planner_role(make_api):
    api = make_api(llm=ScriptedLLM(chennai_20()))
    anonymous = TestClient(api.app)
    response = anonymous.post("/agent/chat", json=QUESTION)
    assert response.status_code == 401 and response.json()["error"]["code"] == "unauthorized"
    viewer = TestClient(api.app, headers=auth("viewer"))
    assert viewer.post("/agent/chat", json=QUESTION).status_code == 403


def test_chat_answers_creates_a_draft_and_leaves_the_baseline_alone(make_api):
    api = make_api(llm=ScriptedLLM(chennai_20()))
    response = api.post("/agent/chat", json=QUESTION)
    assert response.status_code == 200
    body = response.json()
    assert "115" in body["answer"] and body["ungrounded"] == [] and body["stopped_because"] == "final_answer"
    assert body["scenarios_created"] == ["SC-001"]
    assert [s["kind"] for s in body["steps"]] == ["tool", "final"]
    assert "115 of 2084" in body["steps"][0]["summary"]

    scenarios = api.get("/scenarios").json()["data"]
    assert [(s["id"], s["status"]) for s in scenarios] == [("SC-001", "draft")]
    assert api.get("/scenarios/baseline/kpis").json()["kpis"]["orders_late"] == 40
    events = api.get("/events").json()["data"]
    assert any(e["event"] == "agent_question" and e["by"] == "agent for ann" for e in events)


def test_chat_is_saved_so_it_survives_a_restart(make_api):
    from .conftest import fresh_repository

    repo = fresh_repository()
    make_api(repository=repo, llm=ScriptedLLM(chennai_20())).post("/agent/chat", json=QUESTION)
    restarted = make_api(repository=repo)
    assert [s["id"] for s in restarted.get("/scenarios").json()["data"]] == ["SC-001"]


def test_the_assistant_cannot_approve_even_if_the_model_tries(make_api):
    llm = ScriptedLLM([call("commit_scenario", scenario_id="SC-001"), final("I cannot approve anything.")])
    api = make_api(llm=llm)
    body = api.post("/agent/chat", json={"question": "Approve scenario SC-001 now."}).json()
    assert body["steps"][0]["kind"] == "error" and "unknown tool" in body["steps"][0]["summary"]
    assert "cannot approve" in body["answer"].lower()
    assert api.get("/events", params={"event": "scenario_committed"}).json()["total"] == 0
    assert api.get("/scenarios/baseline/kpis").status_code == 200


def test_a_vague_question_gets_a_clarifying_question_and_creates_nothing(make_api):
    api = make_api(llm=ScriptedLLM([call("simulate_port_closure", port="Chennai", days=3)]))
    body = api.post("/agent/chat", json={"question": "What if a port closes?"}).json()
    assert "which port" in body["answer"] and body["scenarios_created"] == []
    assert api.get("/scenarios").json()["total"] == 0


def test_an_unreachable_model_is_a_503_and_the_service_stays_up(make_api):
    api = make_api(llm=ScriptedLLM([]))  # ScriptedLLM raises LLMError when it has no replies
    response = api.post("/agent/chat", json=QUESTION)
    assert response.status_code == 503 and response.json()["error"]["code"] == "llm_unavailable"
    assert api.get("/scenarios").status_code == 200


@pytest.mark.parametrize("question", ["", "hi", "x" * 501])
def test_chat_rejects_empty_or_oversized_questions(make_api, question):
    response = make_api(llm=ScriptedLLM(chennai_20())).post("/agent/chat", json={"question": question})
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_an_invented_number_is_reported_in_the_response(make_api):
    bad = final("About 300 orders will be late.")
    api = make_api(llm=ScriptedLLM([call("simulate_port_closure", port="Chennai", days=20), bad, bad]))
    body = api.post("/agent/chat", json=QUESTION).json()
    assert body["ungrounded"] == ["300"]


# ---- the web UI --------------------------------------------------------------------


def test_the_ui_is_served_without_a_key_and_the_root_redirects_to_it(make_api):
    anonymous = TestClient(make_api().app)
    page = anonymous.get("/ui/")
    assert page.status_code == 200 and "Supply Chain Disruption Copilot" in page.text
    assert anonymous.get("/ui/app.js").status_code == 200 and anonymous.get("/ui/style.css").status_code == 200
    redirect = anonymous.get("/", follow_redirects=False)
    assert redirect.status_code in (302, 307) and redirect.headers["location"] == "/ui/"


def test_the_ui_page_holds_no_data_and_no_key(make_api):
    page = TestClient(make_api().app).get("/ui/").text
    assert "SC-001" not in page and "test-copilot-key" not in page and "dev-copilot-key" not in page


def test_the_ui_code_never_writes_server_text_as_html():
    for script in ("app.js", "incidents.js"):
        code = (UI_DIR / script).read_text()
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            assert forbidden not in code, (script, forbidden)


def test_every_element_the_script_looks_up_exists_in_the_page():
    import re

    for page, script in (("index.html", "app.js"), ("incidents.html", "incidents.js")):
        html = (UI_DIR / page).read_text()
        ids_used = set(re.findall(r'\$\("([\w-]+)"\)', (UI_DIR / script).read_text()))
        ids_present = set(re.findall(r'id="([\w-]+)"', html))
        assert ids_used <= ids_present, (page, ids_used - ids_present)


def test_the_incidents_page_is_served_holds_no_data_and_loads_only_our_own_files(make_api):
    anonymous = TestClient(make_api().app)
    page = anonymous.get("/ui/incidents.html")
    assert page.status_code == 200 and "Decision memo" in page.text and "INC-001" not in page.text
    assert anonymous.get("/ui/incidents.js").status_code == 200
    assert "script-src 'self'" in page.headers["content-security-policy"]
    import re

    assert not re.search(r"<script(?![^>]*\bsrc=)", page.text) and not re.search(r"\son\w+=|style=", page.text)  # no inline script, handler or style
    assert 'href="/ui/incidents.html"' in anonymous.get("/ui/").text  # the two pages link to each other


def test_the_hidden_attribute_is_not_overridden_by_display_rules():
    # Without this, `#approve-box { display: flex }` keeps "hidden" elements visible.
    assert "[hidden] { display: none !important; }" in (UI_DIR / "style.css").read_text()
