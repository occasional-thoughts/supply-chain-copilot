#!/usr/bin/env python3
"""A few real calls against the running system, to prove it works end to end. Used by scripts/up.sh and by CI.

Reads .env for the demo password and the metrics token; talks only to http://127.0.0.1:8000. Standard library only, so it
runs anywhere. Exit code 0 only if every check passes. It creates one draft scenario and approves it as the demo approver
(so run it on a demo system, not a real one; it can be run again, each run commits one more closure), then checks the audit log, the metrics and the health endpoint.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"


def env() -> dict[str, str]:
    values = {}
    path = Path(__file__).resolve().parent.parent / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key] = value
    return values


def call(method, path, body=None, token=None, headers=None):
    request = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310: BASE is the fixed http:// address above, never user input
            raw = response.read()
            return response.status, (json.loads(raw) if raw and response.headers.get_content_type() == "application/json" else raw.decode()), response.headers
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw), exc.headers
        except ValueError:
            return exc.code, raw.decode(), exc.headers


failures = []


def check(name, ok, detail=""):
    print(f"   {'ok  ' if ok else 'FAIL'} {name}{(' - ' + str(detail)) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def main() -> int:
    cfg = env()
    password = cfg.get("DEMO_PASSWORD", "")
    deadline = time.time() + 60
    while True:  # the API may still be starting
        try:
            status, body, _ = call("GET", "/health")
            if status == 200:
                break
        except OSError:
            pass
        if time.time() > deadline:
            print("the API did not become healthy within 60 seconds")
            return 1
        time.sleep(2)
    check("health: database and ERP reachable", body == {"status": "ok", "erp": "reachable", "database": "reachable"}, body)

    status, _, _ = call("GET", "/scenarios")
    check("no token is refused (401)", status == 401, status)
    status, login, _ = call("POST", "/auth/login", {"username": "demo-approver", "password": "wrong password!!"})
    check("wrong password is refused (401)", status == 401, status)

    tokens = {}
    for role in ("viewer", "planner", "approver"):
        status, out, _ = call("POST", "/auth/login", {"username": f"demo-{role}", "password": password})
        check(f"demo-{role} can log in", status == 200 and out.get("role") == role, (status, out))
        tokens[role] = out.get("access_token") if status == 200 else None
    if failures:
        return 1

    status, kpis, _ = call("GET", "/scenarios/baseline/kpis", token=tokens["viewer"])
    baseline_late = kpis["kpis"]["orders_late"]
    check("viewer reads the baseline plan (2084 orders)", status == 200 and kpis["kpis"]["orders_total"] == 2084, kpis)
    change = {"name": "smoke test", "changes": [{"type": "PortClosure", "port": "Chennai", "start": "2027-01-04", "days": 20}]}
    status, _, _ = call("POST", "/scenarios", change, token=tokens["viewer"])
    check("viewer cannot create a scenario (403)", status == 403, status)
    status, created, _ = call("POST", "/scenarios", change, token=tokens["planner"])
    check("planner creates a scenario", status == 201, created)
    sid = created.get("id")
    status, mine, _ = call("GET", f"/scenarios/{sid}/kpis", token=tokens["planner"])
    expected_ok = mine["kpis"]["orders_late"] == 115 if baseline_late == 40 else mine["kpis"]["orders_late"] >= baseline_late
    check("a 20 day Chennai closure: 115 late on a fresh system (baseline 40), never fewer than the baseline on a used one", status == 200 and expected_ok, (baseline_late, mine))
    status, _, _ = call("POST", f"/scenarios/{sid}/commit", token=tokens["planner"])
    check("planner cannot commit (403)", status == 403, status)
    status, done, _ = call("POST", f"/scenarios/{sid}/commit", token=tokens["approver"])
    check("approver commits; the approver is the logged-in user", status == 200 and done.get("approved_by") == "demo-approver", done)
    status, events, _ = call("GET", "/events", token=tokens["approver"])
    check("the audit log shows the commit", status == 200 and any(e["event"] == "committed" and e["by"] == "demo-approver" for e in events["data"]), events)
    status, sec, _ = call("GET", "/security-events?event=access_denied", token=tokens["approver"])
    check("the security log shows the refused attempts", status == 200 and sec["total"] >= 2, sec)

    status, body, headers = call("GET", "/health", headers={"X-Request-ID": "smoke-test-0001"})
    check("responses carry the request id we sent", headers.get("x-request-id") == "smoke-test-0001")
    status, text, _ = call("GET", "/metrics")
    check("metrics are not public (401)", status == 401, status)
    status, text, _ = call("GET", "/metrics", headers={"Authorization": f"Bearer {cfg.get('METRICS_TOKEN', '')}"})
    check("metrics are served with the token", status == 200 and "http_requests_total" in text and 'copilot_commits_total' in text, status)

    print("SMOKE TEST PASSED" if not failures else f"SMOKE TEST FAILED: {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
