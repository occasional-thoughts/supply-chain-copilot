"""Week 5: logs, metrics, request ids and health. A running service must be able to say what it is doing without leaking secrets."""

from __future__ import annotations

import io
import json
import logging
import re

import pytest
import structlog
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from copilot.api.repository import Repository
from copilot.observability import configure_logging
from mock_erp.app import create_app as create_erp_app

from .conftest import CHENNAI_CLOSURE, ERP_KEY, PASSWORD, auth, settings_for_tests

TOKEN = "metrics-token-for-tests-" + "m" * 20


def with_metrics(make_api, **kwargs):
    return make_api(security=settings_for_tests(metrics_token=TOKEN, **kwargs))


def scrape(client, token=TOKEN):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(client.app).get("/metrics", headers=headers)


def sample(text, name, **labels):
    """The value of one Prometheus sample, or None. Labels must match exactly those given."""
    for line in text.splitlines():
        m = re.match(rf"^{name}(\{{(.*)\}})? ([0-9.e+-]+)$", line)
        if not m:
            continue
        found = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2) or ""))
        if all(found.get(k) == v for k, v in labels.items()) and (not labels or set(labels) <= set(found)):
            return float(m.group(3))
    return None


# ---- request ids ---------------------------------------------------------------------------------------------------


def test_every_response_carries_a_request_id(make_api):
    api = make_api()
    one, two = api.get("/scenarios"), api.get("/scenarios")
    assert re.fullmatch(r"[0-9a-f]{32}", one.headers["x-request-id"]) and one.headers["x-request-id"] != two.headers["x-request-id"]


def test_a_tame_client_request_id_is_kept_and_a_hostile_one_is_replaced(make_api):
    api = make_api()
    assert api.get("/scenarios", headers={"X-Request-ID": "trace-abc-12345"}).headers["x-request-id"] == "trace-abc-12345"
    for hostile in ("short", "x" * 200, "has space in it", "a\\nb-fake-log-line", "<script>alert(1)</script>"):
        echoed = api.get("/scenarios", headers={"X-Request-ID": hostile}).headers["x-request-id"]
        assert echoed != hostile and re.fullmatch(r"[0-9a-f]{32}", echoed)


def test_the_request_id_is_on_the_request_line_and_on_lines_written_while_handling_it(make_api):
    """Uses the real JSON logging set-up, because the id reaches other lines through structlog's context variables."""
    api = make_api()
    out = io.StringIO()
    root = logging.getLogger()
    before = list(root.handlers), root.level
    try:
        configure_logging("test-service", "INFO", stream=out)
        api.post("/auth/login", json={"username": "pat", "password": "wrong password!!"}, headers={"X-Request-ID": "trace-login-0001"})
    finally:
        root.handlers = before[0]
        root.setLevel(before[1])
        structlog.reset_defaults()
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    mine = [e for e in lines if e["event"] == "security_event" or (e["event"] == "request" and e.get("route") == "/auth/login")]
    assert len(mine) == 2 and all(e["request_id"] == "trace-login-0001" for e in mine)
    assert all(e["service"] == "test-service" for e in lines)


# ---- logs ---------------------------------------------------------------------------------------------------------


def test_one_request_line_with_who_what_how_long(make_api):
    api = make_api(role="planner")
    with capture_logs() as logs:
        api.get("/scenarios/baseline/kpis")
    (line,) = [e for e in logs if e["event"] == "request" and e["route"] == "/scenarios/{scenario_id}/kpis"]  # (the mock ERP also logs here: same process)
    assert line["method"] == "GET" and line["route"] == "/scenarios/{scenario_id}/kpis" and line["status"] == 200
    assert line["user"] == "pat" and line["duration_ms"] >= 0 and line["log_level"] == "info"


def test_levels_follow_the_outcome(make_api):
    api = make_api()
    with capture_logs() as logs:
        api.get("/scenarios/SC-404")  # 404
        TestClient(api.app).get("/scenarios")  # 401
    ours = [e for e in logs if e["event"] == "request" and e["route"].startswith("/scenarios")]
    assert [(e["status"], e["log_level"]) for e in ours] == [(404, "warning"), (401, "warning")]


def test_logs_never_hold_passwords_tokens_bodies_or_query_strings(make_api):
    api = make_api()
    secret_query = "needle-in-the-query-string"
    with capture_logs() as logs:
        login = api.post("/auth/login", json={"username": "pat", "password": PASSWORD}, params={"leak": secret_query})
        token = login.json()["access_token"]
        api.get("/scenarios", params={"status": secret_query}, headers={"Authorization": f"Bearer {token}"})
        api.post("/scenarios", json={"name": "needle-in-the-body", "changes": [CHENNAI_CLOSURE]})
    text = json.dumps(logs, default=str)
    for forbidden in (PASSWORD, token, secret_query, "needle-in-the-body", "Bearer"):
        assert forbidden not in text, forbidden


def test_an_unexpected_error_is_logged_as_an_error_and_counted_as_a_500(make_api, monkeypatch):
    api = make_api(security=settings_for_tests(metrics_token=TOKEN))
    monkeypatch.setattr(Repository, "list_security_events", lambda self: 1 / 0)
    quiet = TestClient(api.app, headers=auth("approver"), raise_server_exceptions=False)
    with capture_logs() as logs:
        assert quiet.get("/security-events").status_code == 500
    assert any(e["event"] == "request" and e["status"] == 500 and e["log_level"] == "error" for e in logs)
    assert sample(scrape(api).text, "http_requests_total", route="/security-events", status="500") == 1


def test_real_log_output_is_json_with_the_service_name_and_redaction():
    out = io.StringIO()
    root = logging.getLogger()
    before = list(root.handlers), root.level
    try:
        configure_logging("test-service", "INFO", stream=out)
        structlog.get_logger("x").info("hello", password="hunter2", token="abc", detail="fine")
        logging.getLogger("some.library").warning("plain stdlib line")
    finally:
        root.handlers, _ = before
        root.setLevel(before[1])
        structlog.reset_defaults()
    first, second = (json.loads(line) for line in out.getvalue().splitlines())
    assert first["event"] == "hello" and first["service"] == "test-service" and first["level"] == "info" and first["timestamp"].endswith("Z")
    assert first["password"] == "[redacted]" and first["token"] == "[redacted]" and first["detail"] == "fine"
    assert second["event"] == "plain stdlib line" and second["service"] == "test-service"  # libraries' logs are JSON too


# ---- metrics -------------------------------------------------------------------------------------------------------


def test_metrics_do_not_exist_without_a_configured_token_and_need_it_when_there_is_one(make_api):
    assert scrape(make_api(), token=None).status_code == 404  # not configured: the route is a dead end
    api = with_metrics(make_api)
    assert scrape(api, token=None).status_code == 401
    assert scrape(api, token="wrong").status_code == 401
    assert scrape(api, token=TOKEN[:-1]).status_code == 401
    assert scrape(api).status_code == 200 and "http_requests_total" in scrape(api).text
    assert "/metrics" not in api.get("/openapi.json").json()["paths"]


def test_the_login_token_does_not_open_metrics_and_the_metrics_token_does_not_open_the_api(make_api):
    api = with_metrics(make_api)
    assert TestClient(api.app).get("/metrics", headers=auth("approver")).status_code == 401
    assert TestClient(api.app).get("/scenarios", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 401


def test_requests_are_counted_by_route_template_so_labels_cannot_explode(make_api):
    api = with_metrics(make_api)
    api.post("/scenarios", json={"name": "a", "changes": [CHENNAI_CLOSURE]})
    for i in range(30):
        api.get(f"/scenarios/SC-{i:03d}/kpis")  # 30 different real paths, one template
        api.get(f"/no/such/path/{i}")  # 30 paths that match nothing
    text = scrape(api).text
    assert sample(text, "http_requests_total", method="GET", route="/scenarios/{scenario_id}/kpis", status="200") == 1  # SC-001 exists
    assert sample(text, "http_requests_total", method="GET", route="/scenarios/{scenario_id}/kpis", status="404") == 29
    assert sample(text, "http_requests_total", method="GET", route="unmatched", status="404") == 30
    assert "SC-001" not in text and "/no/such" not in text
    series = [line for line in text.splitlines() if line.startswith("http_requests_total{")]
    assert len(series) <= 6


def test_latency_histogram_and_in_flight_gauge_exist(make_api):
    api = with_metrics(make_api)
    api.get("/scenarios")
    text = scrape(api).text
    assert sample(text, "http_request_duration_seconds_count", method="GET", route="/scenarios") == 1
    assert sample(text, "http_request_duration_seconds_bucket", route="/scenarios", le="+Inf") == 1
    assert sample(text, "http_requests_in_flight") == 1  # the scrape itself is in flight while it is being rendered


def test_business_and_security_counters(make_api):
    api = with_metrics(make_api)
    anon = TestClient(api.app)
    anon.post("/auth/login", json={"username": "pat", "password": PASSWORD})
    anon.post("/auth/login", json={"username": "pat", "password": "wrong password!!"})
    anon.post("/auth/login", json={"username": "ghost", "password": "wrong password!!"})
    TestClient(api.app, headers=auth("viewer")).post("/scenarios", json={"name": "x", "changes": []})  # refused: role
    api.post("/scenarios", json={"name": "x", "changes": [CHENNAI_CLOSURE]})
    api.post("/scenarios/SC-001/commit")
    text = scrape(api).text
    assert sample(text, "copilot_logins_total", result="ok") == 1 and sample(text, "copilot_logins_total", result="failed") == 2
    assert sample(text, "copilot_access_denied_total") == 1
    assert sample(text, "copilot_commits_total") == 1
    assert sample(text, "copilot_baseline_version") == 2
    assert sample(text, "copilot_scenarios", status="committed") == 1
    assert sample(text, "copilot_erp_loads_total", result="ok") == 1


def test_rate_limit_counters_and_429_status(make_api):
    api = with_metrics(make_api, login_per_minute=2, login_failures=100)
    anon = TestClient(api.app)
    for _ in range(4):
        anon.post("/auth/login", json={"username": "pat", "password": "wrong password!!"})
    text = scrape(api).text
    assert sample(text, "copilot_rate_limited_total", scope="login_address") == 2
    assert sample(text, "http_requests_total", route="/auth/login", status="429") == 2


def test_refused_by_the_size_limit_still_shows_up_in_the_numbers(make_api):
    api = with_metrics(make_api, max_body_bytes=500)
    api.post("/scenarios", json={"name": "x", "changes": [{"type": "AddStock", "note": "y" * 900}]})
    # refused before routing, so there is no route template to label it with
    assert sample(scrape(api).text, "http_requests_total", route="unmatched", status="413") == 1


def test_failed_erp_loads_are_counted_and_logged():
    import httpx

    from copilot.api.app import create_app
    from copilot.api.erp_client import ErpClient

    def down(request):
        raise httpx.ConnectError("refused")

    repo = Repository()
    from .conftest import seed_users

    seed_users(repo)
    client_erp = ErpClient(httpx.Client(transport=httpx.MockTransport(down), base_url="http://erp.invalid"), "k")
    app = create_app(erp_client=client_erp, repository=repo, security=settings_for_tests(metrics_token=TOKEN))
    api = TestClient(app, headers=auth("viewer"))
    with capture_logs() as logs:
        assert api.get("/scenarios").status_code == 503
    assert any(e["event"] == "erp_load_failed" for e in logs)
    assert sample(TestClient(app).get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).text, "copilot_erp_loads_total", result="failed") == 1


# ---- health --------------------------------------------------------------------------------------------------------


def test_health_reports_database_and_erp(make_api):
    api = make_api()
    assert TestClient(api.app).get("/health").json() == {"status": "ok", "erp": "reachable", "database": "reachable"}


def test_a_database_that_cannot_be_reached_is_a_503_and_shows_in_the_metric(make_api, monkeypatch):
    api = with_metrics(make_api)
    assert sample(scrape(api).text, "copilot_database_up") == 1
    monkeypatch.setattr(Repository, "ping", lambda self: False)
    down = TestClient(api.app).get("/health")
    assert down.status_code == 503 and down.json() == {"status": "degraded", "erp": "reachable", "database": "unreachable"}
    assert sample(scrape(api).text, "copilot_database_up") == 0


def test_health_is_not_rate_limit_exempt_but_does_not_need_a_login(make_api):
    assert TestClient(make_api().app).get("/health").status_code == 200


def test_repository_ping_is_false_for_a_database_that_is_gone(tmp_path):
    repo = Repository(str(tmp_path / "x.db"))
    assert repo.ping() is True
    from sqlalchemy import create_engine

    repo._engine = create_engine(f"sqlite:///{tmp_path}/missing-folder/x.db")  # cannot be opened
    assert repo.ping() is False


# ---- the mock ERP has the same plumbing ----------------------------------------------------------------------------


def test_the_mock_erp_has_request_ids_and_a_token_protected_metrics_route(monkeypatch):
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    erp = TestClient(create_erp_app(api_key=ERP_KEY))
    assert re.fullmatch(r"[0-9a-f]{32}", erp.get("/health").headers["x-request-id"])
    erp.get("/orders", headers={"X-API-Key": ERP_KEY})
    assert erp.get("/metrics").status_code == 401
    text = erp.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).text
    assert sample(text, "http_requests_total", route="/orders", status="200") == 1
    assert 'service="mock-erp"' in text


def test_the_mock_erp_does_not_expose_api_only_metrics(monkeypatch):
    """A database gauge stuck at 0 in the ERP once fired a false 'database unreachable' alert."""
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    text = TestClient(create_erp_app(api_key=ERP_KEY)).get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).text
    assert "copilot_database_up" not in text and "copilot_logins_total" not in text


def test_a_database_failure_during_a_request_is_a_clear_503_not_a_500(make_api, monkeypatch):
    """Found in the 'database is down' drill: every logged-in request used to end as a generic 500."""
    from sqlalchemy.exc import OperationalError

    api = with_metrics(make_api)

    def broken(self, username):
        raise OperationalError("SELECT ...", {}, ConnectionRefusedError("connection refused"))

    monkeypatch.setattr(Repository, "get_user", broken)
    with capture_logs() as logs:
        response = api.get("/scenarios")
        login = TestClient(api.app).post("/auth/login", json={"username": "pat", "password": "x"})
    for r in (response, login):
        assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
    assert any(e["event"] == "database_unavailable" for e in logs)
    assert sample(scrape(api).text, "http_requests_total", route="/scenarios", status="503") == 1
