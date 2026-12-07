"""Creating and changing users. Used by scripts/create_user.py, the dev bootstrap and the tests; the API itself has no
endpoint for it on purpose (a hole in "who may create users" is the classic way roles get bypassed). Users are managed
by whoever runs the server."""

from __future__ import annotations

from copilot.api.repository import Repository
from copilot.api.security import Role, check_username_rules, hash_password


def create_user(repo: Repository, username: str, password: str, role: str) -> None:
    """Raises ValueError for a bad username, a weak password or an unknown role, UserExists for a duplicate."""
    username = username.strip().lower()
    check_username_rules(username)
    Role.parse(role)
    repo.add_user(username, hash_password(password), role)


def set_password(repo: Repository, username: str, password: str) -> bool:
    return repo.update_user(username, password_hash=hash_password(password))


def set_role(repo: Repository, username: str, role: str) -> bool:
    Role.parse(role)
    return repo.update_user(username, role=role)


def set_active(repo: Repository, username: str, active: bool) -> bool:
    return repo.update_user(username, active=active)
