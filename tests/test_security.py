"""Week 4: who may do what, and what happens when someone misbehaves.

Four groups:
  1. the role matrix: every route, every role, exactly what is allowed and what is refused
  2. logging in and tokens: wrong passwords, lockout, expired / forged / tampered tokens
  3. abuse: too many requests, oversized bodies, injection-style strings, webhook addresses that point inward
  4. the audit logs and the passwords/secrets themselves
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from copilot.agent import ScriptedLLM
from copilot.agent.prompt import FINAL
from copilot.api import security
from copilot.api.app import create_app
from copilot.api.erp_client import ErpClient
from copilot.api.repository import Repository, UserExists
from copilot.api.security import (
    ALGORITHM,
    ISSUER,
    Principal,
    RateLimiter,
    Role,
    TokenError,
    TokenService,
    clean_for_log,
    hash_password,
    verify_password,
)
from copilot.api.users import create_user, set_active, set_password, set_role
from copilot.api.webhooks import check_webhook_target, resolve_host

from .conftest import (
    CHENNAI_CLOSURE,
    ERP_KEY,
    JWT_SECRET,
    PASSWORD,
    ROLE_USERS,
    auth,
    fresh_repository,
    restartable_target,
    seed_users,
    settings_for_tests,
    token_for,
)

ROLES = ["viewer", "planner", "approver"]
CHAT = {"question": "What if the Chennai port is closed for 20 days?"}
CHAT_SCRIPT = [
    {"action": "simulate_port_closure", "arguments": {"port": "Chennai", "days": 20}},
    {"action": FINAL, "answer": "A 20-day Chennai closure makes 115 of 2084 orders late, 94.5% on time. That is 75 more than the baseline."},
]


def login(client, username, password=PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


def anonymous(api):
    return TestClient(api.app)


def as_(api, who):
    return TestClient(api.app, headers=auth(who))


# =====================================================================================================================
# 1. The role matrix
# =====================================================================================================================

# (method, path, JSON body, lowest role allowed, status when allowed). SC-001 and a webhook are created first.
# This table is written out by hand ON PURPOSE: changing who may use a route means editing it here, in review.
MATRIX = [
    ("GET", "/auth/me", None, "viewer", 200),
    ("GET", "/scenarios", None, "viewer", 200),
    ("GET", "/scenarios/SC-001", None, "viewer", 200),
    ("GET", "/scenarios/baseline/kpis", None, "viewer", 200),
    ("GET", "/scenarios/SC-001/orders", None, "viewer", 200),
    ("GET", "/scenarios/SC-001/planned-orders", None, "viewer", 200),
    ("GET", "/compare?ids=SC-001", None, "viewer", 200),
    ("GET", "/scenarios/SC-001/proposed-fixes", None, "viewer", 200),
    ("POST", "/scenarios", {"name": "matrix", "changes": [CHENNAI_CLOSURE]}, "planner", 201),
    ("POST", "/scenarios/SC-001/changes", {"changes": [{"type": "AddStock", "item_id": "RM-001", "qty": 1}]}, "planner", 200),
    ("POST", "/agent/chat", CHAT, "planner", 200),
    ("GET", "/incidents", None, "viewer", 200),
    ("GET", "/incidents/INC-001", None, "viewer", 200),
    ("GET", "/incidents/INC-001/memo", None, "viewer", 200),
    ("POST", "/incidents", {"port": "Shanghai", "days": 3}, "planner", 202),
    ("POST", "/incidents/INC-001/reinvestigate", None, "planner", 202),
    ("POST", "/incidents/INC-002/reject", None, "approver", 200),
    ("POST", "/incidents/INC-001/approve", None, "approver", 200),  # before the baseline refresh, which would make the memo stale
    ("GET", "/events", None, "approver", 200),
    ("GET", "/security-events", None, "approver", 200),
    ("GET", "/webhooks", None, "approver", 200),
    ("POST", "/webhooks", {"url": "https://example.test/other"}, "approver", 201),
    ("DELETE", "/webhooks/WH-PLACEHOLDER", None, "approver", 204),
    ("POST", "/baseline/refresh", None, "approver", 200),
    ("POST", "/scenarios/SC-001/commit", None, "approver", 200),  # last: it makes SC-001 read-only
]
# "/" only redirects to the web page; /metrics has its own bearer token (tested in test_observability.py)
PUBLIC = {("GET", "/health"), ("POST", "/auth/login"), ("GET", "/"), ("GET", "/metrics")}


def _fixture_app(make_api, incidents=False):
    api = make_api(llm=ScriptedLLM(CHAT_SCRIPT * 3), incident_search={"max_evaluations": 4})
    assert api.post("/scenarios", json={"name": "first", "changes": [CHENNAI_CLOSURE]}).status_code == 201
    if incidents:  # two incidents with a response waiting: one to approve, one to reject (the matrix needs them; other tests count scenarios)
        for days in (20, 21):
            assert api.post("/incidents", json={"port": "Chennai", "days": days}).status_code == 202
    webhook_id = api.post("/webhooks", json={"url": "https://example.test/hook"}).json()["id"]
    return api, webhook_id


def _template(path: str) -> str:
    """'/scenarios/SC-001/kpis?x=1' -> '/scenarios/{scenario_id}/kpis', the way the app declares it."""
    path = path.split("?")[0]
    path = re.sub(r"^/scenarios/(SC-001|baseline)", "/scenarios/{scenario_id}", path)
    path = re.sub(r"^/incidents/INC-00\d", "/incidents/{incident_id}", path)
    return path.replace("/webhooks/WH-PLACEHOLDER", "/webhooks/{webhook_id}")


def test_every_route_is_either_public_or_has_a_role_and_the_table_matches():
    """A new route that forgets its role check fails here, before it can ship."""
    from fastapi.routing import APIRoute

    app = create_app(
        jwt_secret=JWT_SECRET, erp_client=ErpClient(httpx.Client(base_url="http://erp.invalid"), "k"),
        repository=Repository(), security=settings_for_tests(),
    )

    def roles_demanded(dependant):
        for dep in dependant.dependencies:
            role = getattr(dep.call, "required_role", None)
            if role is not None:
                yield role
            yield from roles_demanded(dep)

    declared, unprotected = {}, set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue  # docs pages and the static web page: they hold no data
        for method in route.methods - {"HEAD", "OPTIONS"}:
            roles = list(roles_demanded(route.dependant))
            if roles:
                declared[(method, route.path)] = max(roles)
            else:
                unprotected.add((method, route.path))

    assert unprotected == PUBLIC, f"routes with no role check: {unprotected - PUBLIC}"
    table = {(m, _template(p)): Role.parse(r) for m, p, _, r, _ in MATRIX}
    assert declared == table, f"code and test table disagree: {set(declared.items()) ^ set(table.items())}"


@pytest.mark.parametrize("who", [None, *ROLES])
def test_role_matrix(make_api, who):
    """Every route called as every kind of caller (not logged in, viewer, planner, approver)."""
    api, webhook_id = _fixture_app(make_api, incidents=True)
    caller = anonymous(api) if who is None else as_(api, who)
    problems = []
    for method, path, body, minimum, ok_status in MATRIX:
        path = path.replace("WH-PLACEHOLDER", webhook_id)
        response = caller.request(method, path, json=body)
        if who is None:
            expected = 401
        elif Role.parse(who) >= Role.parse(minimum):
            expected = ok_status
        else:
            expected = 403
        if response.status_code != expected:
            problems.append(f"{who or 'anonymous'} {method} {path}: expected {expected}, got {response.status_code} {response.text[:120]}")
    assert not problems, "\n".join(problems)


def test_refused_calls_change_nothing(make_api):
    """A planner cannot commit, a viewer cannot create: and afterwards the data is exactly as before."""
    api, _ = _fixture_app(make_api)
    before = api.get("/scenarios/baseline/kpis").json()["kpis"]
    planner, viewer = as_(api, "planner"), as_(api, "viewer")
    assert planner.post("/scenarios/SC-001/commit").status_code == 403
    assert viewer.post("/scenarios", json={"name": "x", "changes": [CHENNAI_CLOSURE]}).status_code == 403
    assert viewer.post("/scenarios/SC-001/changes", json={"changes": [CHENNAI_CLOSURE]}).status_code == 403
    assert planner.post("/webhooks", json={"url": "https://example.test/evil"}).status_code == 403
    assert planner.post("/baseline/refresh").status_code == 403
    assert api.get("/scenarios/baseline/kpis").json()["kpis"] == before
    assert api.get("/scenarios/SC-001").json()["status"] == "draft"
    assert [s["id"] for s in api.get("/scenarios").json()["data"]] == ["SC-001"]
    assert len(api.get("/webhooks").json()) == 1
    assert api.get("/events", params={"event": "committed"}).json()["total"] == 0


def test_a_viewer_who_sends_a_planners_body_is_still_refused(make_api):
    api, _ = _fixture_app(make_api)
    response = as_(api, "viewer").post("/scenarios", json={"name": "x", "changes": [CHENNAI_CLOSURE], "role": "approver"})
    assert response.status_code in (403, 422)  # refused either way, and never treated as an approver
    assert api.get("/scenarios").json()["total"] == 1


def test_the_role_comes_from_the_database_not_the_token(make_api):
    api, _ = _fixture_app(make_api)
    repo = api.app.state.repo
    client = as_(api, "viewer")
    assert client.post("/scenarios", json={"name": "x", "changes": [CHENNAI_CLOSURE]}).status_code == 403
    set_role(repo, "vic", "planner")  # same token, new role
    assert client.post("/scenarios", json={"name": "x", "changes": [CHENNAI_CLOSURE]}).status_code == 201
    set_role(repo, "vic", "viewer")
    assert client.post("/scenarios", json={"name": "y", "changes": [CHENNAI_CLOSURE]}).status_code == 403


def test_a_disabled_user_loses_access_at_once_even_with_a_valid_token(make_api):
    api, _ = _fixture_app(make_api)
    client = as_(api, "planner")
    assert client.get("/scenarios").status_code == 200
    set_active(api.app.state.repo, "pat", False)
    assert client.get("/scenarios").status_code == 401
    assert login(anonymous(api), "pat").status_code == 401  # and cannot log in again
    set_active(api.app.state.repo, "pat", True)
    assert client.get("/scenarios").status_code == 200


def test_who_did_it_in_the_audit_log_is_the_token_not_the_request(make_api):
    api, _ = _fixture_app(make_api)
    planner = as_(api, "planner")
    created = planner.post("/scenarios", json={"name": "by pat", "changes": [CHENNAI_CLOSURE]})
    assert created.status_code == 201
    claim = planner.post("/scenarios", json={"name": "claims", "changes": [CHENNAI_CLOSURE], "by": "ann"})
    assert claim.status_code == 422  # a client cannot say who it is
    api.post("/scenarios/SC-002/commit")
    events = api.get("/events", params={"page_size": 500}).json()["data"]
    assert [e["by"] for e in events if e["event"] == "created" and e["scenario_id"] == "SC-002"] == ["pat"]
    assert [e["by"] for e in events if e["event"] == "committed"] == ["ann"]


def test_the_assistant_acts_for_the_user_who_asked_and_never_commits(make_api):
    api, _ = _fixture_app(make_api)
    planner = as_(api, "planner")
    body = planner.post("/agent/chat", json=CHAT).json()
    assert body["scenarios_created"] == ["SC-002"]
    events = api.get("/events", params={"page_size": 500}).json()["data"]
    assert any(e["event"] == "agent_question" and e["by"] == "agent for pat" for e in events)
    assert api.get("/scenarios/SC-002").json()["status"] == "draft"


def test_every_protected_operation_documents_401_and_403_in_the_spec(make_api):
    spec = make_api().get("/openapi.json").json()
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            if (method.upper(), path) in PUBLIC:
                continue
            assert {"401", "403"} <= set(op["responses"]) or path == "/auth/me", f"{method} {path}"
    assert "HTTPBearer" in spec["components"]["securitySchemes"]


# =====================================================================================================================
# 2. Logging in and tokens
# =====================================================================================================================


def test_login_returns_a_token_that_works_and_says_the_role(make_api):
    api = make_api()
    out = login(anonymous(api), "pat")
    assert out.status_code == 200
    body = out.json()
    assert body["role"] == "planner" and body["token_type"] == "bearer" and body["expires_in"] == 30 * 60
    me = anonymous(api).get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.json() == {"username": "pat", "role": "planner"}


def test_login_is_not_case_sensitive_for_the_username_only(make_api):
    api = make_api()
    assert login(anonymous(api), "PAT").status_code == 200
    assert login(anonymous(api), "pat", PASSWORD.upper()).status_code == 401


def test_wrong_password_unknown_user_and_disabled_user_look_identical(make_api):
    api = make_api()
    set_active(api.app.state.repo, "vic", False)
    answers = [login(anonymous(api), "pat", "not the password"), login(anonymous(api), "nobody-here"), login(anonymous(api), "vic")]
    assert {a.status_code for a in answers} == {401}
    assert len({json.dumps(a.json(), sort_keys=True) for a in answers}) == 1  # so it cannot be used to list usernames
    assert answers[0].json()["error"]["code"] == "invalid_credentials"


def test_an_unknown_user_still_costs_a_password_check(make_api, monkeypatch):
    """Timing: 'no such user' must not be faster than 'wrong password'. We check the decoy hash is really computed."""
    calls = []
    real = security.verify_password
    monkeypatch.setattr("copilot.api.app.spend_time_like_a_password_check", lambda pw: calls.append(pw))
    monkeypatch.setattr("copilot.api.app.verify_password", lambda pw, h: calls.append("real") or real(pw, h))
    api = make_api()
    login(anonymous(api), "nobody-here", "x")
    login(anonymous(api), "pat", "x")
    assert calls == ["x", "real"]


def test_five_wrong_passwords_lock_the_username_even_for_the_right_password(make_api):
    now = [1000.0]
    api = make_api(security=settings_for_tests(limiter_clock=lambda: now[0]))
    client = anonymous(api)
    for _ in range(5):
        assert login(client, "pat", "wrong password!!").status_code == 401
    locked = login(client, "pat", PASSWORD)
    assert locked.status_code == 429 and locked.json()["error"]["code"] == "rate_limited"
    assert int(locked.headers["Retry-After"]) >= 1
    assert login(client, "vic").status_code == 200  # somebody else is not affected
    now[0] += 301  # the window passes
    assert login(client, "pat", PASSWORD).status_code == 200


def test_a_good_login_clears_the_failure_count(make_api):
    api = make_api()
    client = anonymous(api)
    for _ in range(4):
        login(client, "pat", "wrong password!!")
    assert login(client, "pat").status_code == 200
    for _ in range(4):
        assert login(client, "pat", "wrong password!!").status_code == 401  # a fresh count of four, not locked yet


def test_too_many_login_attempts_from_one_address_are_refused(make_api):
    api = make_api(security=settings_for_tests(login_per_minute=3, login_failures=100))
    client = anonymous(api)
    codes = [login(client, f"user{i}", "wrong password!!").status_code for i in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_login_needs_both_fields_and_refuses_extra_ones_and_huge_ones(make_api):
    client = anonymous(make_api())
    assert client.post("/auth/login", json={"username": "pat"}).status_code == 422
    assert client.post("/auth/login", json={"username": "pat", "password": PASSWORD, "role": "approver"}).status_code == 422
    assert client.post("/auth/login", json={"username": "pat", "password": "x" * 129}).status_code == 422
    assert client.post("/auth/login", json={"username": "p" * 65, "password": "x"}).status_code == 422
    assert client.post("/auth/login", content=b"not json", headers={"content-type": "application/json"}).status_code == 422
    assert client.post("/auth/login", json=["pat", PASSWORD]).status_code == 422


def test_login_works_while_the_erp_is_down(make_api, erp):
    def down(request):
        raise httpx.ConnectError("refused")

    repo = fresh_repository()
    seed_users(repo)
    app = create_app(
        erp_client=ErpClient(httpx.Client(transport=httpx.MockTransport(down), base_url="http://erp.invalid"), "k"),
        repository=repo, security=settings_for_tests(),
    )
    client = TestClient(app)
    assert login(client, "ann").status_code == 200
    assert client.get("/scenarios", headers=auth("approver")).status_code == 503  # the ERP error, not a login error


# ---- tokens -------------------------------------------------------------------------------------------------------


def _forge(claims=None, key=JWT_SECRET, algorithm=ALGORITHM, headers=None):
    now = datetime.now(timezone.utc)
    body = {"sub": "ann", "iss": ISSUER, "iat": now, "exp": now + timedelta(minutes=30)}
    body.update(claims or {})
    return jwt.encode(body, key, algorithm=algorithm, headers=headers)


def _alg_none_token(username="ann"):
    import base64

    def b64(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    now = int(datetime.now(timezone.utc).timestamp())
    return f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64({'sub': username, 'iss': ISSUER, 'iat': now, 'exp': now + 1800})}."


def _bad_tokens():
    good = _forge()
    header, payload, signature = good.split(".")
    flipped = signature[:-2] + ("AA" if signature[-2:] != "AA" else "BB")
    admin_payload = jwt.utils.base64url_encode(json.dumps({"sub": "ann", "iss": ISSUER, "iat": 1, "exp": 4102444800}).encode()).decode()
    return {
        "expired": _forge({"exp": datetime.now(timezone.utc) - timedelta(seconds=5), "iat": datetime.now(timezone.utc) - timedelta(hours=1)}),
        "wrong secret": _forge(key="another-secret-" + "x" * 40),
        "signature flipped": f"{header}.{payload}.{flipped}",
        "payload swapped, old signature": f"{header}.{admin_payload}.{signature}",
        "alg none": _alg_none_token(),
        "wrong algorithm HS512 (right key)": _forge(algorithm="HS512"),
        "wrong issuer": _forge({"iss": "someone-else"}),
        "no expiry": jwt.encode({"sub": "ann", "iss": ISSUER, "iat": 1}, JWT_SECRET, algorithm=ALGORITHM),
        "no subject": jwt.encode({"iss": ISSUER, "iat": 1, "exp": 4102444800}, JWT_SECRET, algorithm=ALGORITHM),
        "subject is a number": _forge({"sub": 5}),
        "unknown user": _forge({"sub": "ghost"}),
        "garbage": "not.a.token",
        "empty-looking": "....",
        "very long garbage": "a" * 5000,
    }


@pytest.mark.parametrize("name", list(_bad_tokens()))
def test_bad_tokens_are_refused_with_the_same_401(make_api, name):
    api = make_api()
    response = anonymous(api).get("/scenarios", headers={"Authorization": f"Bearer {_bad_tokens()[name]}"})
    assert response.status_code == 401, name
    assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("header", ["", "Bearer", "Bearer ", "Basic YW5uOnB3", "Token abc", "bearer-without-space"])
def test_other_ways_of_sending_credentials_are_refused(make_api, header):
    api = make_api()
    assert anonymous(api).get("/scenarios", headers={"Authorization": header}).status_code == 401


def test_the_old_shared_api_key_header_no_longer_opens_anything(make_api):
    api = make_api()
    assert anonymous(api).get("/scenarios", headers={"X-API-Key": "test-copilot-key"}).status_code == 401


def test_the_error_does_not_say_why_a_token_failed(make_api):
    api = make_api()
    messages = {
        anonymous(api).get("/scenarios", headers={"Authorization": f"Bearer {t}"}).json()["error"]["message"]
        for name, t in _bad_tokens().items() if name not in ("garbage", "empty-looking", "very long garbage")
    }
    assert len(messages) == 1  # expired, forged and unknown-user all read the same


def test_a_token_stops_working_when_its_lifetime_is_over():
    now = [datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)]
    service = TokenService(JWT_SECRET, lifetime_minutes=30, clock=lambda: now[0])
    token = service.issue("ann")
    assert service.read(token) == "ann"
    now[0] += timedelta(minutes=29, seconds=59)
    assert service.read(token) == "ann"
    now[0] += timedelta(seconds=1)
    with pytest.raises(TokenError):
        service.read(token)


def test_a_short_signing_secret_is_refused():
    with pytest.raises(RuntimeError, match="at least 32"):
        TokenService("short")


def test_tokens_from_one_server_do_not_work_on_another_with_a_different_secret(make_api):
    api = make_api()
    other = TokenService("a-different-secret-" + "z" * 40).issue("ann")
    assert anonymous(api).get("/scenarios", headers={"Authorization": f"Bearer {other}"}).status_code == 401


# =====================================================================================================================
# 3. Abuse: rate, size, strange input, webhook targets
# =====================================================================================================================


def test_too_many_requests_from_one_address_get_429_with_retry_after(make_api):
    now = [0.0]
    api = make_api(security=settings_for_tests(ip_per_minute=5, limiter_clock=lambda: now[0]))
    client = anonymous(api)
    codes = [client.get("/health").status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2
    refused = client.get("/health")
    assert refused.json()["error"]["code"] == "rate_limited" and int(refused.headers["Retry-After"]) >= 1
    now[0] += 61
    assert client.get("/health").status_code == 200


def test_the_assistant_has_its_own_stricter_limit_per_user(make_api):
    api = make_api(llm=ScriptedLLM(CHAT_SCRIPT * 5), security=settings_for_tests(chat_per_minute=2))
    pat, ann = as_(api, "planner"), as_(api, "approver")
    assert pat.post("/agent/chat", json=CHAT).status_code == 200
    assert pat.post("/agent/chat", json=CHAT).status_code == 200
    third = pat.post("/agent/chat", json=CHAT)
    assert third.status_code == 429 and third.json()["error"]["code"] == "rate_limited"
    assert ann.post("/agent/chat", json=CHAT).status_code == 200  # another user has their own allowance


def test_a_refused_assistant_call_does_not_reach_the_model(make_api):
    llm = ScriptedLLM(CHAT_SCRIPT)
    api = make_api(llm=llm, security=settings_for_tests(chat_per_minute=1))
    api.post("/agent/chat", json=CHAT)
    used = len(llm._replies) if hasattr(llm, "_replies") else None
    assert api.post("/agent/chat", json=CHAT).status_code == 429
    if used is not None:
        assert len(llm._replies) == used


def test_the_rate_limiter_forgets_idle_keys_so_invented_keys_cannot_fill_memory():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0], max_keys=50)
    for i in range(50):
        limiter.check(f"k{i}", 1, 10)
    now[0] += 11
    for i in range(50, 60):
        limiter.check(f"k{i}", 1, 10)
    assert len(limiter._hits) <= 20


def test_an_oversized_body_is_refused_before_it_is_read(make_api):
    api = make_api(security=settings_for_tests(max_body_bytes=2000))
    big = {"name": "x", "changes": [{"type": "AddStock", "item_id": "RM-001", "qty": 1, "note": "y" * 3000}]}
    response = api.post("/scenarios", json=big)
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    assert api.get("/scenarios").json()["total"] == 0


def test_a_body_that_lies_about_its_size_or_has_no_size_is_still_cut_off(make_api):
    api = make_api(security=settings_for_tests(max_body_bytes=2000))

    def chunks():  # no Content-Length at all: sent in pieces
        for _ in range(10):
            yield b'{"name": "' + b"x" * 500 + b'"}'

    streamed = api.post("/scenarios", content=chunks(), headers={"content-type": "application/json"})
    assert streamed.status_code == 413
    assert api.post("/scenarios", content=b"{}", headers={"content-length": "abc"}).status_code == 400


def test_a_body_just_under_the_limit_is_fine(make_api):
    api = make_api(security=settings_for_tests(max_body_bytes=2000))
    assert api.post("/scenarios", json={"name": "ok", "changes": [CHENNAI_CLOSURE]}).status_code == 201


def test_field_limits(make_api):
    api = make_api()
    assert api.post("/scenarios", json={"name": "n" * 121, "changes": []}).status_code == 422
    assert api.post("/scenarios", json={"name": "", "changes": []}).status_code == 422
    assert api.post("/scenarios", json={"name": "many", "changes": [CHENNAI_CLOSURE] * 51}).status_code == 422
    assert api.get("/compare", params={"ids": [f"SC-{i}" for i in range(11)]}).status_code == 422
    assert api.get("/scenarios", params={"page_size": 501}).status_code == 422
    assert api.get("/scenarios", params={"page": 0}).status_code == 422
    assert api.post("/webhooks", json={"url": "https://example.test/" + "a" * 2000}).status_code == 422
    assert api.post("/agent/chat", json={"question": "x" * 501}).status_code == 422


INJECTIONS = [
    "'; DROP TABLE scenarios; --",
    "\" OR \"1\"=\"1",
    "Robert'); DELETE FROM users; --",
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "{{7*7}} ${7*7} %s %(name)s",
    "../../etc/passwd",
    "one line FAKE-LOG-LINE: login_ok by root",
    "ünïcödé 名前 🚚",
]


@pytest.mark.parametrize("text", INJECTIONS)
def test_injection_style_strings_are_stored_as_plain_text_and_break_nothing(make_api, text):
    api = make_api()
    created = api.post("/scenarios", json={"name": text, "changes": [CHENNAI_CLOSURE]})
    assert created.status_code == 201
    assert api.get(f"/scenarios/{created.json()['id']}").json()["name"] == text  # exactly what was sent
    assert api.get("/scenarios/baseline/kpis").json()["kpis"]["orders_late"] == 40
    assert api.app.state.repo.get_user("ann") is not None  # the users table is still there
    assert api.get("/events").status_code == 200
    page = api.get("/scenarios")
    assert page.headers["content-type"].startswith("application/json") and page.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("text", INJECTIONS)
def test_injection_style_ids_and_filters_are_just_not_found(make_api, text):
    api = make_api()
    from urllib.parse import quote

    assert api.get("/scenarios/" + quote(text, safe="")).status_code in (404, 422)
    assert api.get("/scenarios", params={"status": text}).status_code == 200  # an unknown status matches nothing
    assert api.get("/scenarios/baseline/orders", params={"item_id": text}).json()["total"] == 0
    assert api.get("/events", params={"event": text}).json()["total"] == 0
    assert api.delete("/webhooks/" + quote(text, safe="")).status_code in (404, 422)


@pytest.mark.parametrize("text", INJECTIONS)
def test_injection_style_login_names_and_passwords_get_a_plain_401(make_api, text):
    api = make_api()
    assert login(anonymous(api), text, text).status_code == 401
    assert login(anonymous(api), "pat' OR '1'='1", "x' OR '1'='1").status_code == 401
    assert api.app.state.repo.get_user("pat") is not None


def test_strange_values_inside_changes_give_a_clean_422_never_a_500(make_api):
    api = make_api()
    start = CHENNAI_CLOSURE["start"]
    bad_changes = [
        {"type": "PortClosure", "port": "Chennai", "start": start, "days": 10**30},
        {"type": "PortClosure", "port": "Chennai", "start": start, "days": -5},
        {"type": "PortClosure", "port": "Chennai", "start": start, "days": "ten"},
                {"type": "PortClosure", "port": "Chennai", "start": "2027-13-45", "days": 3},
        {"type": "PortClosure", "port": "Atlantis", "start": start, "days": 3},
        {"type": "PortClosure", "port": "x" * 5000, "start": start, "days": 3},
        {"type": "__class__"}, {"type": None}, {"type": ["PortClosure"]}, {}, {"nothing": 1},
        {"type": "AddStock", "item_id": "NOPE", "qty": 1}, {"type": "AddStock", "item_id": "RM-001", "qty": -10**12},
        {"type": "SetLeadTime", "item_id": "RM-001", "lead_time_days": 10**9},
        "a string", 5, None, [1, 2],
    ]
    for change in bad_changes:
        response = api.post("/scenarios", json={"name": "bad", "changes": [change]})
        assert response.status_code in (201, 422), (change, response.status_code, response.text[:150])
    infinite = b'{"name": "inf", "changes": [{"type": "PortClosure", "port": "Chennai", "start": "2027-01-04", "days": 1e400}]}'
    assert api.post("/scenarios", content=infinite, headers={"content-type": "application/json"}).status_code == 422
    nan_premium = b'{"name": "nan", "changes": [{"type": "SetLeadTime", "item_id": "RM-001", "lead_time_days": 3, "unit_premium": NaN}]}'
    assert api.post("/scenarios", content=nan_premium, headers={"content-type": "application/json"}).status_code == 422
    assert api.get("/scenarios/baseline/kpis").json()["kpis"]["orders_late"] == 40


def test_a_control_character_in_a_name_does_not_crash_the_database(make_api):
    api = make_api()
    for name in ("null\u0000byte", "two\nlines", "tab\there"):
        assert api.post("/scenarios", json={"name": name, "changes": [CHENNAI_CLOSURE]}).status_code == 422
    assert api.get("/scenarios").json()["total"] == 0


def test_unknown_routes_and_methods_give_the_standard_error_shape(make_api):
    api = make_api()
    assert api.get("/nothing-here").json()["error"]["code"] == "not_found"
    assert api.put("/scenarios").json()["error"]["code"] == "method_not_allowed"


def test_an_unexpected_failure_does_not_leak_internals(make_api, monkeypatch):
    api = make_api()
    anon = TestClient(api.app, headers=auth("approver"), raise_server_exceptions=False)
    monkeypatch.setattr(Repository, "list_security_events", lambda self: 1 / 0)
    response = anon.get("/security-events")
    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal_error", "message": "something went wrong on our side"}}


# ---- webhook targets (server-side request forgery) ----------------------------------------------------------------

BLOCKED_URLS = [
    "http://127.0.0.1:8000/", "http://localhost/", "http://localhost:5432/", "http://127.1/", "http://2130706433/",
    "http://0x7f000001/", "http://0.0.0.0/", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/",
    "http://172.16.0.1/", "http://192.168.1.1/", "http://100.64.0.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "http://[fe80::1]/", "http://[fd00::1]/", "http://user:pw@example.test/", "http://example.test:99999/", "ftp://example.test/",
    "file:///etc/passwd", "gopher://example.test/", "http:///nohost", "javascript:alert(1)",
]


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_webhook_addresses_that_point_inward_are_refused(url):
    with pytest.raises(ValueError):
        check_webhook_target(url, resolve_host)  # the real name lookup: "localhost" really resolves to 127.0.0.1


def test_public_addresses_pass():
    check_webhook_target("https://example.test/hook", lambda host: ["93.184.216.34"])
    check_webhook_target("http://8.8.8.8/hook")
    check_webhook_target("https://example.test/hook", lambda host: ["2606:2800:220:1:248:1893:25c8:1946"])


def test_a_name_with_any_private_address_is_refused_and_an_unresolvable_one_too():
    with pytest.raises(ValueError, match="private"):
        check_webhook_target("https://sneaky.test/", lambda host: ["93.184.216.34", "10.1.2.3"])
    with pytest.raises(ValueError, match="does not resolve"):
        check_webhook_target("https://nowhere.test/", lambda host: [])

    def broken(host):
        raise OSError("no dns")

    with pytest.raises(ValueError, match="does not resolve"):
        check_webhook_target("https://nowhere.test/", broken)


def test_the_private_address_switch_is_for_development_only():
    check_webhook_target("http://127.0.0.1:9000/hook", allow_private=True)
    with pytest.raises(ValueError):
        check_webhook_target("http://127.0.0.1:9000/hook", allow_private=False)


def test_registering_an_inward_webhook_through_the_api_is_a_422(make_api):
    api = make_api()
    for url in ("http://127.0.0.1:8000/", "http://169.254.169.254/", "http://[::1]/", "http://user:pw@example.test/"):
        response = api.post("/webhooks", json={"url": url})
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_url", url
    assert api.get("/webhooks").json() == []
    private = make_api(security=settings_for_tests(allow_private_webhooks=True))
    assert private.post("/webhooks", json={"url": "http://127.0.0.1:9000/hook"}).status_code == 201


def test_the_address_is_checked_again_at_delivery_time(make_api, webhook_calls):
    """DNS can change after registration: point the name at a private address and nothing is sent."""
    where = {"ip": "93.184.216.34"}
    api = make_api(resolver=lambda host: [where["ip"]])
    api.post("/webhooks", json={"url": "https://example.test/hook"})
    api.post("/scenarios", json={"name": "x", "changes": [CHENNAI_CLOSURE]})
    where["ip"] = "10.0.0.7"
    assert api.post("/scenarios/SC-001/commit").status_code == 200  # the commit itself is not affected
    assert webhook_calls["requests"] == []
    failed = [e for e in api.get("/events").json()["data"] if e["event"] == "webhook_failed"]
    assert len(failed) == 1 and "blocked" in failed[0]["detail"]


def test_webhook_delivery_does_not_follow_redirects():
    from copilot.api.webhooks import WebhookDispatcher

    assert WebhookDispatcher()._client.follow_redirects is False


# ---- what comes back from the ERP is untrusted too ---------------------------------------------------------------


def _erp_answering(handler):
    return ErpClient(httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp.invalid"), "k")


@pytest.mark.parametrize(
    "body",
    [b"<html>not json</html>", b"[]", b'{"data": "x"}', b'{"plan_start": 5}', b'{"plan_start": "2027-01-04", "data": [{}], "total_pages": 1}', b"null"],
)
def test_a_malformed_erp_answer_is_an_erp_error_not_a_crash(body):
    from copilot.api.erp_client import ErpError

    client = _erp_answering(lambda request: httpx.Response(200, content=body))
    with pytest.raises(ErpError):
        client.load_dataset()


def test_an_erp_that_never_stops_paging_is_cut_off():
    from copilot.api.erp_client import MAX_PAGES, ErpError

    calls = []

    def endless(request):
        calls.append(request.url.path)
        if request.url.path == "/meta":
            return httpx.Response(200, json={"plan_start": "2027-01-04"})
        return httpx.Response(200, json={"data": [], "page": 1, "page_size": 500, "total": 10**9, "total_pages": 10**9})

    with pytest.raises(ErpError, match="refusing"):
        _erp_answering(endless).load_dataset()
    assert len(calls) <= MAX_PAGES + 2  # it stopped asking


def test_a_hostile_erp_gives_a_503_through_the_api():
    repo = fresh_repository()
    seed_users(repo)
    app = create_app(erp_client=_erp_answering(lambda request: httpx.Response(200, content=b"<html>")), repository=repo, security=settings_for_tests())
    response = TestClient(app, headers=auth("viewer")).get("/scenarios")
    assert response.status_code == 503 and response.json()["error"]["code"] == "erp_unavailable"


# ---- headers --------------------------------------------------------------------------------------------------------


def test_security_headers_on_the_api_and_the_page(make_api):
    api = make_api()
    answer = api.get("/scenarios")
    assert answer.headers["x-content-type-options"] == "nosniff" and answer.headers["x-frame-options"] == "DENY"
    assert answer.headers["cache-control"] == "no-store" and answer.headers["referrer-policy"] == "no-referrer"
    page = anonymous(api).get("/ui/")
    assert "script-src 'self'" in page.headers["content-security-policy"] and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "content-security-policy" not in anonymous(api).get("/health").headers
    assert "content-security-policy" not in anonymous(api).get("/docs").headers  # the docs page loads scripts from a CDN


def test_no_cors_headers_so_other_websites_cannot_call_the_api_from_a_browser(make_api):
    response = anonymous(make_api()).options("/scenarios", headers={"Origin": "https://evil.test", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in response.headers


# =====================================================================================================================
# 4. Audit logs, passwords and secrets
# =====================================================================================================================


def test_security_log_records_logins_failures_and_refusals_with_who_and_when(make_api):
    api = make_api()
    client = anonymous(api)
    login(client, "pat")
    login(client, "pat", "wrong password!!")
    login(client, "ghost", "wrong password!!")
    as_(api, "planner").post("/scenarios/SC-001/commit")  # refused (and SC-001 does not exist, but the role check comes first)
    events = api.get("/security-events", params={"page_size": 500}).json()["data"]
    kinds = [(e["event"], e["username"]) for e in reversed(events)]
    assert kinds == [("login_ok", "pat"), ("login_failed", "pat"), ("login_failed", "ghost"), ("access_denied", "pat")]
    denied = events[0]
    assert "POST /scenarios/SC-001/commit" in denied["detail"] and "needs approver" in denied["detail"]
    assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", denied["time"])
    assert api.get("/security-events", params={"event": "login_failed"}).json()["total"] == 2


def test_the_security_log_never_contains_a_password_or_a_token(make_api):
    api = make_api()
    login(anonymous(api), "pat", "my secret guess 123")
    token = login(anonymous(api), "pat").json()["access_token"]
    text = json.dumps(api.get("/security-events").json()) + json.dumps(api.get("/events").json())
    assert "my secret guess 123" not in text and PASSWORD not in text and token not in text


def test_log_forging_through_a_username_is_neutralised(make_api):
    api = make_api()
    login(anonymous(api), "x\nlogin_ok by root", "wrong password!!")
    login(anonymous(api), "y" * 64, "wrong password!!")
    events = api.get("/security-events").json()["data"]
    assert all("\n" not in e["username"] and "\r" not in e["username"] for e in events)
    assert max(len(e["username"]) for e in events) <= 64
    assert clean_for_log("a\x00b\x1bc\x7fd") == "a?b?c?d" and len(clean_for_log("z" * 1000, 50)) == 50


def test_webhook_changes_are_in_the_security_log(make_api):
    api = make_api()
    wid = api.post("/webhooks", json={"url": "https://example.test/hook"}).json()["id"]
    api.delete(f"/webhooks/{wid}")
    events = [(e["event"], e["username"]) for e in api.get("/security-events").json()["data"]]
    assert events == [("webhook_deleted", "ann"), ("webhook_registered", "ann")]


def test_the_security_log_survives_a_restart(make_api, tmp_path):
    target = restartable_target(tmp_path)
    first = make_api(Repository(target))
    login(anonymous(first), "pat", "wrong password!!")
    second = make_api(Repository(target))
    assert second.get("/security-events").json()["total"] == 1


def test_the_log_has_no_edit_or_delete_route(make_api):
    api = make_api()
    for method in ("put", "patch", "delete", "post"):
        for path in ("/events", "/security-events"):
            assert getattr(api, method)(path).status_code in (404, 405)


# ---- passwords --------------------------------------------------------------------------------------------------


def test_passwords_are_stored_salted_and_hashed():
    one, two = hash_password(PASSWORD), hash_password(PASSWORD)
    assert one != two  # a different salt each time
    assert PASSWORD not in one and one.startswith("scrypt$")
    assert verify_password(PASSWORD, one) and verify_password(PASSWORD, two)
    assert not verify_password(PASSWORD + "x", one) and not verify_password("", one)


@pytest.mark.parametrize("stored", ["", "plain-text", "scrypt$1$2$3", "md5$a$b$c$d$e", "scrypt$x$y$z$zz$zz", "scrypt$16384$8$1$nothex$nothex"])
def test_a_damaged_stored_hash_means_no_not_a_crash(stored):
    assert verify_password(PASSWORD, stored) is False


def test_password_rules():
    for bad in ("short", "x" * 11, "x" * 129):
        with pytest.raises(ValueError):
            hash_password(bad)


def test_the_database_holds_only_hashes(make_api):
    api = make_api()
    for user in api.app.state.repo.list_users():
        assert user.password_hash.startswith("scrypt$") and PASSWORD not in user.password_hash


def test_creating_users(make_api):
    repo = Repository()
    create_user(repo, "  Maya ", "a long enough password", "planner")
    assert repo.get_user("maya").role == "planner"
    with pytest.raises(UserExists):
        create_user(repo, "maya", "another long password", "viewer")
    for bad_name in ("", "a", "Has Space", "semi;colon", "x" * 40, "-lead", "na\nme", "../x"):
        with pytest.raises(ValueError):
            create_user(repo, bad_name, "a long enough password", "viewer")
    with pytest.raises(ValueError):
        create_user(repo, "okname", "a long enough password", "superuser")
    with pytest.raises(ValueError):
        create_user(repo, "okname", "short", "viewer")
    assert repo.get_user("okname") is None  # a refused user was not half-created
    set_password(repo, "maya", "a brand new password!")
    assert verify_password("a brand new password!", repo.get_user("maya").password_hash)


def test_there_is_no_way_to_create_or_promote_users_through_the_api(make_api):
    api = make_api()
    for method, path in (("post", "/users"), ("post", "/auth/register"), ("put", "/users/pat"), ("patch", "/users/pat"), ("post", "/auth/signup")):
        assert getattr(api, method)(path, json={"username": "eve", "password": PASSWORD, "role": "approver"}).status_code in (404, 405)
    assert api.app.state.repo.get_user("eve") is None


# ---- secrets ------------------------------------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", ".hypothesis", ".pytest_cache", "__pycache__", "data", ".git", "node_modules"}
SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "cloud or API key": re.compile(r"\b(AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|xox[bap]-[A-Za-z0-9-]{20,})\b"),
    "long literal secret": re.compile(r"""(?i)(jwt_secret|secret_key|api_key|password|passwd)\s*=\s*["'][A-Za-z0-9+/_\-]{16,}["']"""),
}


def _project_text_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and not (set(path.relative_to(ROOT).parts) & SKIP_DIRS) and path.suffix in {".py", ".js", ".html", ".md", ".sh", ".yml", ".yaml", ".toml", ".ini", ".json", ".txt", ".example", ""}:
            yield path


def test_no_secrets_are_written_into_project_files():
    found = []
    for path in _project_text_files():
        if path.name in ("test_security.py", "conftest.py") or path.suffix == ".json" and "openapi" in path.name:
            continue
        text = path.read_text(errors="ignore")
        for label, pattern in SECRET_PATTERNS.items():
            for match in pattern.finditer(text):
                found.append(f"{path.relative_to(ROOT)}: {label}: {match.group(0)[:40]}")
    assert not found, "\n".join(found)


def test_env_files_are_ignored_by_git_and_the_example_holds_placeholders_only():
    ignored = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in ignored and ".env.local" in ignored
    example = (ROOT / ".env.example").read_text()
    assert "COPILOT_JWT_SECRET" in example and "COPILOT_API_KEY" not in example
    for line in example.splitlines():
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            assert len(value) < 40 and (not value or "change" in value.lower() or value.startswith(("http", "copilot")) or value.isdigit()), line


def test_the_secret_comes_only_from_the_environment(monkeypatch, erp):
    monkeypatch.delenv("COPILOT_JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="COPILOT_JWT_SECRET"):
        create_app(erp_client=ErpClient(erp, ERP_KEY), repository=Repository())
    monkeypatch.setenv("COPILOT_JWT_SECRET", "e" * 48)
    assert create_app(erp_client=ErpClient(erp, ERP_KEY), repository=Repository()) is not None
    monkeypatch.setenv("COPILOT_JWT_SECRET", "too short")
    with pytest.raises(RuntimeError, match="at least 32"):
        create_app(erp_client=ErpClient(erp, ERP_KEY), repository=Repository())
