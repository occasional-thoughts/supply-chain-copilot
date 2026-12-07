"""The database tables, described once. Alembic migrations (migrations/) create them; the Repository reads and writes them.

The same definitions work on SQLite (local development, tests) and PostgreSQL (the real database).
"""

from __future__ import annotations

from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, Text

metadata = MetaData()

scenarios = Table(
    "scenarios",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", Text, nullable=False),
    Column("parent_id", String),
    Column("status", String, nullable=False),
    Column("changes_json", Text, nullable=False),
    Column("committed_by", String),
    Column("commit_seq", Integer),
)

events = Table(
    "events",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("time", String, nullable=False),
    Column("event", String, nullable=False),
    Column("scenario_id", String, nullable=False),
    Column("by", String, nullable=False),
    Column("detail", Text, nullable=False, server_default=""),
)

webhooks = Table(
    "webhooks",
    metadata,
    Column("id", String, primary_key=True),
    Column("url", Text, nullable=False),
    Column("secret", Text, nullable=False),
)

meta = Table(
    "meta",
    metadata,
    Column("key", String, primary_key=True),
    Column("value", Text, nullable=False),
)

users = Table(
    "users",
    metadata,
    Column("username", String, primary_key=True),
    Column("password_hash", Text, nullable=False),  # scrypt hash with its own salt; the password itself is never stored
    Column("role", String, nullable=False),  # viewer, planner or approver
    Column("active", Boolean, nullable=False),
    Column("created_at", String, nullable=False),
)

# Who logged in, who failed, who was refused. Kept apart from `events` (what changed in the plans) so that logging in
# does not depend on the ERP being reachable, and so the two logs can be read by different people later.
security_events = Table(
    "security_events",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("time", String, nullable=False),
    Column("event", String, nullable=False),
    Column("username", String, nullable=False),
    Column("detail", Text, nullable=False, server_default=""),
)

# Disruption notices and what the system found out about them. The whole incident (including its decision memo) is kept as
# JSON, because it is read and shown as a whole; only the id and the status are columns, so open ones can be found.
incidents = Table(
    "incidents",
    metadata,
    Column("id", String, primary_key=True),
    Column("status", String, nullable=False),
    Column("data_json", Text, nullable=False),
)
