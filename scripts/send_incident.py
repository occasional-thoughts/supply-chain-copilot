#!/usr/bin/env python3
"""Send a disruption notice to a running system and watch it investigate itself. A demo of the incident flow.

    scripts/dev_up.sh                                          # in another terminal
    .venv/bin/python scripts/send_incident.py Chennai 20       # report, wait for the memo, print it
    .venv/bin/python scripts/send_incident.py Chennai 20 --approve   # also approve it as demo-approver

It logs in as demo-planner (and demo-approver for --approve) using the password in .env.local. Standard library only, talks to
http://127.0.0.1:8000. Approving changes the baseline of that running system: do this on a demo system only.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parent.parent


def password(role: str) -> str:
    keys = (f"PASSWORD_DEMO_{role.upper()}=", "DEMO_PASSWORD=")
    for name in (".env.local", ".env"):
        path = ROOT / name
        if path.exists():
            for line in path.read_text().splitlines():
                if line.startswith(keys):
                    return line.split("=", 1)[1].strip()
    sys.exit("no demo password found in .env.local or .env")


def call(method, path, body=None, token=None):
    request = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310: BASE is the fixed http:// address above
            raw = response.read().decode()
            return response.status, (json.loads(raw) if response.headers.get_content_type() == "application/json" else raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def login(role: str) -> str:
    status, out = call("POST", "/auth/login", {"username": f"demo-{role}", "password": password(role)})
    if status != 200:
        sys.exit(f"login as demo-{role} failed: {status} {out}")
    return out["access_token"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("port")
    ap.add_argument("days", type=int)
    ap.add_argument("--start-in-days", type=int, default=0)
    ap.add_argument("--approve", action="store_true")
    args = ap.parse_args()
    planner = login("planner")
    status, incident = call("POST", "/incidents", {"port": args.port, "days": args.days, "start_in_days": args.start_in_days, "source": "send_incident.py"}, planner)
    if status != 202:
        print(f"refused: {status} {incident}")
        return 1
    iid = incident["id"]
    print(f"{iid} received; the system is investigating (a few seconds to under a minute)...")
    started = time.time()
    while True:
        status, incident = call("GET", f"/incidents/{iid}", token=planner)
        if incident["status"] not in ("received", "investigating"):
            break
        if time.time() - started > 300:
            print("still investigating after 5 minutes; giving up waiting")
            return 1
        time.sleep(2)
    print(f"{iid}: {incident['status']} after {time.time() - started:.0f} s\n")
    status, memo = call("GET", f"/incidents/{iid}/memo", token=planner)
    print(memo)
    if args.approve:
        if incident["status"] != "awaiting_approval":
            print("\nnothing to approve")
            return 0
        status, done = call("POST", f"/incidents/{iid}/approve", {"note": "approved from send_incident.py"}, login("approver"))
        print(f"\napprove: {status} {done}")
        return 0 if status == 200 else 1
    print(f"\nNothing has changed. To decide: POST /incidents/{iid}/approve or /reject as an approver (or rerun with --approve).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
