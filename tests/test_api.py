"""Tests for the Copilot API: auth, scenarios, plans, approval, webhooks, persistence."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from copilot.api.app import create_app
from copilot.api.erp_client import ErpClient
from copilot.api.repository import Repository
from copilot.api.webhooks import SIGNATURE_HEADER, verify_signature

from .conftest import CHENNAI_CLOSURE, ERP_KEY, auth, fresh_repository, restartable_target, seed_users, settings_for_tests


def seeded():
    repo = fresh_repository()
    seed_users(repo)
    return repo


def create(api, name="Chennai closed", changes=None, parent_id=None):
    body = {"name": name, "changes": changes if changes is not None else [CHENNAI_CLOSURE]}
    if parent_id:
        body["parent_id"] = parent_id
    return api.post("/scenarios", json=body)


# ---- authentication ----------------------------------------------------------
# Logging in, tokens and roles are tested in tests/test_security.py.


def test_health_needs_no_token_and_reports_the_erp(make_api):
    anonymous = TestClient(make_api().app)
    assert anonymous.get("/health").json() == {"status": "ok", "erp": "reachable", "database": "reachable"}


def test_app_refuses_to_start_without_a_signing_secret(monkeypatch, erp):
    monkeypatch.delenv("COPILOT_JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="COPILOT_JWT_SECRET"):
        create_app(erp_client=ErpClient(erp, ERP_KEY), repository=fresh_repository())


# ---- the integration with the ERP ---------------------------------------------


def test_baseline_plan_matches_planning_the_erp_data_directly(api):
    kpis = api.get("/scenarios/baseline/kpis").json()["kpis"]
    assert kpis["orders_total"] == 2084 and kpis["orders_late"] == 40


def test_an_unreachable_erp_gives_a_clear_503_and_the_service_stays_up():
    def down(request):
        raise httpx.ConnectError("connection refused")

    erp_client = ErpClient(httpx.Client(transport=httpx.MockTransport(down), base_url="http://erp.invalid"), "k")
    client = TestClient(create_app(erp_client=erp_client, repository=seeded(), security=settings_for_tests()), headers=auth("viewer"))
    assert client.get("/health").json() == {"status": "ok", "erp": "unreachable", "database": "reachable"}
    response = client.get("/scenarios")
    assert response.status_code == 503 and response.json()["error"]["code"] == "erp_unavailable"


def test_the_erp_rejecting_our_key_surfaces_as_503(erp):
    client = TestClient(create_app(erp_client=ErpClient(erp, "wrong-erp-key"), repository=seeded(), security=settings_for_tests()), headers=auth("viewer"))
    assert client.get("/scenarios").status_code == 503


# ---- scenarios -----------------------------------------------------------------


def test_creating_a_scenario_returns_201_and_a_location(api):
    response = create(api)
    assert response.status_code == 201
    assert response.headers["location"] == f"/scenarios/{response.json()['id']}"
    assert response.json()["status"] == "draft"
    assert response.json()["changes"][0]["type"] == "PortClosure"


def test_scenario_list_is_paginated_and_filterable(api):
    for n in range(5):
        create(api, name=f"s{n}")
    body = api.get("/scenarios", params={"page_size": 2, "page": 3}).json()
    assert body["total"] == 5 and len(body["data"]) == 1 and body["total_pages"] == 3
    assert api.get("/scenarios", params={"status": "committed"}).json()["total"] == 0


def test_unknown_scenario_is_a_404_in_the_standard_format(api):
    response = api.get("/scenarios/SC-999")
    assert response.status_code == 404 and response.json()["error"]["code"] == "scenario_not_found"


@pytest.mark.parametrize(
    "changes",
    [
        [{"type": "DeleteEverything"}],
        [{"type": "PortClosure", "port": "Chennai"}],  # missing fields
        [{"type": "PortClosure", "port": "Atlantis", "start": "2027-01-04", "days": 5}],
        [{"type": "PortClosure", "port": "Chennai", "start": "not-a-date", "days": 5}],
    ],
)
def test_invalid_changes_are_422_and_nothing_is_stored(api, changes):
    response = create(api, changes=changes)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_change"
    assert api.get("/scenarios").json()["total"] == 0


def test_invalid_request_bodies_are_422_with_field_names(api):
    response = api.post("/scenarios", json={"changes": []})  # no name
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == "body.name"


def test_branching_from_an_unknown_parent_is_a_404(api):
    assert create(api, parent_id="SC-404").status_code == 404


def test_adding_changes_to_a_scenario(api):
    sid = create(api).json()["id"]
    response = api.post(f"/scenarios/{sid}/changes", json={"changes": [{"type": "AddStock", "item_id": "RM-001", "qty": 10}]})
    assert response.status_code == 200 and len(response.json()["changes"]) == 2


# ---- plans, comparison, fixes --------------------------------------------------


def test_scenario_kpis_show_the_closure_hurts(api):
    sid = create(api).json()["id"]
    base = api.get("/scenarios/baseline/kpis").json()["kpis"]
    disrupted = api.get(f"/scenarios/{sid}/kpis").json()["kpis"]
    assert disrupted["orders_late"] > base["orders_late"]


def test_late_orders_are_paginated_and_carry_a_root_cause(api):
    sid = create(api).json()["id"]
    body = api.get(f"/scenarios/{sid}/orders", params={"late_only": True, "page_size": 10}).json()
    assert body["total"] > 10 and len(body["data"]) == 10
    assert all(o["late_days"] > 0 and o["cause_chain"] for o in body["data"])


def test_planned_orders_can_be_filtered(api):
    body = api.get("/scenarios/baseline/planned-orders", params={"action": "buy", "item_id": "RM-001", "page_size": 500}).json()
    assert body["total"] > 0 and all(po["action"] == "buy" and po["item_id"] == "RM-001" for po in body["data"])


def test_compare_shows_the_reference_first(api):
    sid = create(api).json()["id"]
    rows = api.get("/compare", params={"ids": [sid]}).json()
    assert rows[0]["name"] == "Baseline" and rows[1]["scenario_id"] == sid
    assert rows[1]["late_orders_delta"] > 0


def test_compare_rows_carry_the_same_kpis_as_the_kpis_endpoint(api):
    """User story 2: the table a planner sees must equal the per-scenario figures."""
    sid = create(api).json()["id"]
    rows = api.get("/compare", params={"ids": [sid]}).json()
    for row, path in ((rows[0], "/scenarios/baseline/kpis"), (rows[1], f"/scenarios/{sid}/kpis")):
        assert row["kpis"] == api.get(path).json()["kpis"]


def test_compare_with_an_unknown_id_is_a_404(api):
    assert api.get("/compare", params={"ids": ["SC-404"]}).status_code == 404


def test_proposed_fixes_can_be_created_as_child_scenarios_and_helped(api):
    sid = create(api).json()["id"]
    fixes = api.get(f"/scenarios/{sid}/proposed-fixes").json()
    assert fixes
    child = create(api, name=fixes[0]["name"], changes=fixes[0]["changes"], parent_id=sid)
    assert child.status_code == 201
    rows = api.get("/compare", params={"ids": [child.json()["id"]], "against": sid}).json()
    assert rows[1]["late_orders_delta"] < 0 and rows[1]["extra_cost"] > 0


# ---- the approval gate ---------------------------------------------------------


def test_commit_takes_the_approver_from_the_token_not_from_the_request(api):
    sid = create(api).json()["id"]
    claimed = api.post(f"/scenarios/{sid}/commit", json={"approved_by": "somebody else"})
    assert claimed.status_code == 422  # the field no longer exists; a client cannot name the approver
    assert api.get("/scenarios/baseline/kpis").json()["kpis"]["orders_late"] == 40
    assert api.get(f"/scenarios/{sid}").json()["status"] == "draft"


def test_commit_changes_the_baseline_and_is_audited(api):
    sid = create(api).json()["id"]
    disrupted = api.get(f"/scenarios/{sid}/kpis").json()["kpis"]
    response = api.post(f"/scenarios/{sid}/commit")
    assert response.status_code == 200
    assert response.json() == {"scenario_id": sid, "baseline_version": 2, "approved_by": "ann"}
    assert api.get("/scenarios/baseline/kpis").json()["kpis"] == disrupted
    committed = [e for e in api.get("/events").json()["data"] if e["event"] == "committed"]
    assert committed[0]["by"] == "ann"


def test_committing_twice_is_a_409_and_editing_a_committed_scenario_too(api):
    sid = create(api).json()["id"]
    api.post(f"/scenarios/{sid}/commit")
    assert api.post(f"/scenarios/{sid}/commit").status_code == 409
    edit = api.post(f"/scenarios/{sid}/changes", json={"changes": [{"type": "AddStock", "item_id": "RM-001", "qty": 1}]})
    assert edit.status_code == 409


# ---- webhooks ------------------------------------------------------------------


def test_registering_a_webhook_returns_the_secret_once(api):
    created = api.post("/webhooks", json={"url": "https://example.test/hook"})
    assert created.status_code == 201 and len(created.json()["secret"]) >= 16
    listed = api.get("/webhooks").json()
    assert listed == [{"id": created.json()["id"], "url": "https://example.test/hook"}]  # no secret


@pytest.mark.parametrize("url", ["ftp://example.test", "not a url", "http://", "javascript:alert(1)"])
def test_webhook_urls_must_be_http_or_https(api, url):
    assert api.post("/webhooks", json={"url": url}).status_code == 422


def test_deleting_webhooks(api):
    wid = api.post("/webhooks", json={"url": "https://example.test/hook"}).json()["id"]
    assert api.delete(f"/webhooks/{wid}").status_code == 204
    assert api.delete(f"/webhooks/{wid}").status_code == 404


def test_commit_sends_a_signed_webhook(api, webhook_calls):
    secret = api.post("/webhooks", json={"url": "https://example.test/hook"}).json()["secret"]
    sid = create(api).json()["id"]
    api.post(f"/scenarios/{sid}/commit")

    (request,) = webhook_calls["requests"]
    payload = json.loads(request.content)
    assert payload["event"] == "scenario.committed"
    assert payload["scenario_id"] == sid and payload["approved_by"] == "ann" and payload["baseline_version"] == 2
    assert verify_signature(secret, request.content, request.headers[SIGNATURE_HEADER])
    assert not verify_signature("some-other-secret", request.content, request.headers[SIGNATURE_HEADER])
    assert not verify_signature(secret, request.content + b" ", request.headers[SIGNATURE_HEADER])
    delivered = [e for e in api.get("/events").json()["data"] if e["event"] == "webhook_delivered"]
    assert len(delivered) == 1


def test_a_failing_webhook_is_retried_logged_and_does_not_break_the_commit(api, webhook_calls):
    webhook_calls["status"] = 500
    api.post("/webhooks", json={"url": "https://example.test/hook"})
    sid = create(api).json()["id"]
    assert api.post(f"/scenarios/{sid}/commit").status_code == 200
    assert len(webhook_calls["requests"]) == 2  # two attempts
    failed = [e for e in api.get("/events").json()["data"] if e["event"] == "webhook_failed"]
    assert len(failed) == 1 and "HTTP 500" in failed[0]["detail"]


def test_a_webhook_answering_4xx_is_not_retried(api, webhook_calls):
    webhook_calls["status"] = 404
    api.post("/webhooks", json={"url": "https://example.test/hook"})
    sid = create(api).json()["id"]
    api.post(f"/scenarios/{sid}/commit")
    assert len(webhook_calls["requests"]) == 1


# ---- persistence ---------------------------------------------------------------


def test_scenarios_events_and_the_committed_baseline_survive_a_restart(make_api, tmp_path):
    db = restartable_target(tmp_path)
    first = make_api(Repository(db))
    parent = create(first).json()["id"]
    child = create(first, name="child", changes=[{"type": "AddStock", "item_id": "RM-001", "qty": 10}], parent_id=parent).json()["id"]
    draft = create(first, name="independent", changes=[{"type": "SetLeadTime", "item_id": "RM-002", "lead_time_days": 3}]).json()["id"]
    first.post(f"/scenarios/{parent}/commit")
    kpis_before = {s: first.get(f"/scenarios/{s}/kpis").json()["kpis"] for s in ("baseline", child, draft)}
    events_before = first.get("/events", params={"page_size": 500}).json()["total"]

    second = make_api(Repository(db))  # "restart": a new app, new store, same database file

    assert {s["id"] for s in second.get("/scenarios").json()["data"]} == {parent, child, draft}
    assert second.get(f"/scenarios/{parent}").json()["status"] == "committed"
    assert second.get(f"/scenarios/{parent}").json()["committed_by"] == "ann"
    assert second.get(f"/scenarios/{child}").json()["parent_id"] is None  # re-pointed at the new baseline
    for scenario_id, expected in kpis_before.items():
        assert second.get(f"/scenarios/{scenario_id}/kpis").json()["kpis"] == expected
    assert second.get("/events", params={"page_size": 500}).json()["total"] == events_before
    assert create(second, name="after restart").json()["id"] == "SC-004"  # ids keep counting


def test_refreshing_from_the_erp_keeps_committed_scenarios(api):
    sid = create(api).json()["id"]
    api.post(f"/scenarios/{sid}/commit")
    before = api.get("/scenarios/baseline/kpis").json()["kpis"]
    response = api.post("/baseline/refresh")
    assert response.status_code == 200 and response.json()["baseline_version"] == 3
    assert api.get("/scenarios/baseline/kpis").json()["kpis"] == before
