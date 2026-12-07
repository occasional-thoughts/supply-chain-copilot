"""First-run setup for local development: make secrets, make three demo users (one per role).

Writes .env.local (permissions 600, ignored by git) holding a random signing secret, a random ERP key and a random
password for each demo user, then creates the users in the database. Safe to run again: an existing .env.local is kept,
and users that exist are left alone. Nothing secret is ever printed except the demo passwords, once, on the first run.

Used by scripts/dev_up.sh. Demo users are for development only; a real deployment creates its own with scripts/create_user.py.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from copilot.api.repository import Repository, UserExists
from copilot.api.users import create_user

ENV_FILE = ROOT / ".env.local"
DEMO_USERS = {"demo-viewer": "viewer", "demo-planner": "planner", "demo-approver": "approver"}


def read_env() -> dict[str, str]:
    values = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key] = value
    return values


def main() -> None:
    values = read_env()
    first_run = not values
    if first_run:
        values = {"COPILOT_JWT_SECRET": secrets.token_urlsafe(48), "ERP_API_KEY": secrets.token_urlsafe(24)}
        for name in DEMO_USERS:
            values[f"PASSWORD_{name.upper().replace('-', '_')}"] = secrets.token_urlsafe(12) + "-Aa1"
        values["COPILOT_ALLOW_PRIVATE_WEBHOOKS"] = "1"  # development only: lets a webhook point at localhost
        # Create with owner-only permissions from the start, so the file is never readable by others, even briefly.
        fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write("# Local development secrets. Created by scripts/dev_bootstrap.py. Never commit this file.\n")
            handle.write("".join(f"{k}={v}\n" for k, v in values.items()))

    repo = Repository(os.environ.get("COPILOT_DATABASE_URL") or os.environ.get("COPILOT_DB_PATH", "copilot.db"))
    created = []
    for name, role in DEMO_USERS.items():
        try:
            create_user(repo, name, values[f"PASSWORD_{name.upper().replace('-', '_')}"], role)
            created.append((name, role))
        except UserExists:
            pass
    repo.close()
    if first_run or created:
        print("Demo users (development only). Passwords are in .env.local:")
        for name, role in created:
            print(f"  {name}  ({role})")


if __name__ == "__main__":
    main()
