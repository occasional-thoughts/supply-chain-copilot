"""Create a user, change a password or role, or switch an account on or off. Run by whoever runs the server.

    .venv/bin/python scripts/create_user.py add maya planner        (asks for the password; nothing is echoed)
    .venv/bin/python scripts/create_user.py password maya
    .venv/bin/python scripts/create_user.py role maya approver
    .venv/bin/python scripts/create_user.py disable maya            (or: enable maya)
    .venv/bin/python scripts/create_user.py list

The database is the same one the API uses: COPILOT_DATABASE_URL, else COPILOT_DB_PATH, else copilot.db.
The password is typed at a prompt on purpose: a password given on the command line lands in the shell history.
Roles: viewer, planner, approver.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from copilot.api.repository import Repository, UserExists
from copilot.api.users import create_user, set_active, set_password, set_role


def ask_password() -> str:
    first = getpass.getpass("Password (at least 12 characters): ")
    if first != getpass.getpass("Again: "):
        raise ValueError("the two passwords differ")
    return first


def main(argv: list[str]) -> int:
    repo = Repository(os.environ.get("COPILOT_DATABASE_URL") or os.environ.get("COPILOT_DB_PATH", "copilot.db"))
    try:
        match argv:
            case ["add", name, role]:
                create_user(repo, name, ask_password(), role)
                print(f"created {name.strip().lower()} ({role})")
            case ["password", name]:
                print("changed" if set_password(repo, name.strip().lower(), ask_password()) else f"no such user: {name}")
            case ["role", name, role]:
                print("changed" if set_role(repo, name.strip().lower(), role) else f"no such user: {name}")
            case ["disable" | "enable" as action, name]:
                print("done" if set_active(repo, name.strip().lower(), action == "enable") else f"no such user: {name}")
            case ["list"]:
                for u in repo.list_users():
                    print(f"{u.username:<20} {u.role:<9} {'active' if u.active else 'DISABLED'}")
            case _:
                print(__doc__)
                return 2
    except (ValueError, UserExists) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
