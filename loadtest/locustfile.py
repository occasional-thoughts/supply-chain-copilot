"""Load test for the Copilot API. Simulated people log in once and then mostly read plans; some create scenarios.

Not included: the assistant (/agent/chat), which waits for a local language model and is limited to 6 questions a minute per
user anyway, and commits (each one changes the baseline for everyone). Run it with loadtest/run.sh, which steps through
increasing numbers of users and writes the results to loadtest/results/.

Needs the stack running (scripts/up.sh). Reads DEMO_PASSWORD from .env. To measure the service and not the rate limiter,
start the API with the per-address limits raised (run.sh does that and puts the defaults back afterwards).
"""

import itertools
import random
from pathlib import Path

from locust import HttpUser, between, task

PASSWORD = next(
    (line.split("=", 1)[1].strip() for line in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines() if line.startswith("DEMO_PASSWORD=")),
    "",
)
_counter = itertools.count(1)


class Person(HttpUser):
    wait_time = between(0.5, 2)  # a person looking at a screen, not a script hammering

    def on_start(self):
        self.mine: list[str] = []
        role = "planner" if next(_counter) % 4 == 0 else "viewer"  # one planner for every three viewers
        self.role = role
        with self.client.post("/auth/login", json={"username": f"demo-{role}", "password": PASSWORD}, name="POST /auth/login (first)", catch_response=True) as r:
            if r.status_code != 200:
                r.failure(f"login failed: {r.status_code}")
                self.stop()
                return
            self.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def get(self, path, name):
        return self.client.get(path, headers=self.headers, name=name)

    @task(6)
    def baseline_numbers(self):
        self.get("/scenarios/baseline/kpis", "GET /scenarios/baseline/kpis")

    @task(4)
    def list_scenarios(self):
        self.get("/scenarios?page_size=50", "GET /scenarios")

    @task(3)
    def late_orders(self):
        self.get("/scenarios/baseline/orders?late_only=true&page_size=50", "GET /scenarios/{id}/orders")

    @task(2)
    def compare(self):
        ids = "&".join(f"ids={i}" for i in self.mine[-3:]) if self.mine else None
        if ids:
            self.get(f"/compare?{ids}", "GET /compare")

    @task(2)
    def planned_orders(self):
        self.get("/scenarios/baseline/planned-orders?page_size=100", "GET /scenarios/{id}/planned-orders")

    @task(1)
    def health(self):
        self.client.get("/health", name="GET /health")

    @task(1)
    def login_again(self):
        self.client.post("/auth/login", json={"username": f"demo-{self.role}", "password": PASSWORD}, name="POST /auth/login")

    @task(1)
    def create_and_inspect_scenario(self):
        if self.role != "planner":
            return
        body = {"name": f"load test {random.randint(1, 10**6)}", "changes": [{"type": "PortClosure", "port": random.choice(["Chennai", "Mumbai"]), "start": "2027-01-04", "days": random.randint(3, 30)}]}
        with self.client.post("/scenarios", json=body, headers=self.headers, name="POST /scenarios", catch_response=True) as r:
            if r.status_code == 201:
                sid = r.json()["id"]
                self.mine.append(sid)
            else:
                r.failure(f"{r.status_code}")
                return
        self.get(f"/scenarios/{sid}/kpis", "GET /scenarios/{id}/kpis (new scenario)")
