"""Storage, so scenarios, the audit log and webhooks survive a restart. Works on SQLite and PostgreSQL.

The baseline itself is not stored here: it always comes fresh from the ERP.
What we store is what the ERP does not know: scenarios (as lists of changes),
who committed what and in which order, the audit log and registered webhooks.
On startup the baseline is rebuilt as "ERP data + committed scenarios, replayed
in order".

`Repository("copilot.db")` or `Repository(":memory:")` uses SQLite and creates the tables itself (development and tests).
`Repository("postgresql+psycopg://user:password@host:5434/copilot")` uses PostgreSQL, where the tables must already exist:
run `alembic upgrade head` first. A database that is not migrated is refused with a clear message instead of failing later.

Not thread-safe by itself. The API holds a lock around every call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import create_engine, delete, func, inspect, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from copilot.api import db
from copilot.scenarios import Scenario, ScenarioStore, change_from_dict


class SchemaNotMigrated(RuntimeError):
    """The database exists but its tables are not there (or not current)."""


@dataclass
class WebhookRecord:
    id: str
    url: str
    secret: str


@dataclass
class UserRecord:
    username: str
    password_hash: str
    role: str
    active: bool


class UserExists(ValueError):
    pass


def database_url(target: str) -> str:
    """A path or ':memory:' means SQLite; anything containing '://' is already a database URL."""
    if "://" in target:
        return target
    return "sqlite://" if target == ":memory:" else f"sqlite:///{target}"


def _engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        if url == "sqlite://":  # in memory: every connection must see the same database
            return create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


class Repository:
    def __init__(self, target: str = ":memory:") -> None:
        self.url = database_url(target)
        self._engine = _engine(self.url)
        self.is_sqlite = self._engine.dialect.name == "sqlite"
        if self.is_sqlite:
            db.metadata.create_all(self._engine)
        else:
            try:
                self._require_migrated()
            except SchemaNotMigrated:
                self._engine.dispose()  # do not leave a connection open to a database we are refusing
                raise
        with self._engine.connect() as conn:
            self._events_saved = conn.execute(select(func.count()).select_from(db.events)).scalar_one()

    def _require_migrated(self) -> None:
        present = set(inspect(self._engine).get_table_names())
        missing = sorted(t for t in db.metadata.tables if t not in present)
        if missing:
            raise SchemaNotMigrated(f"tables missing: {', '.join(missing)}. Run: .venv/bin/alembic upgrade head")

    def close(self) -> None:
        self._engine.dispose()

    def ping(self) -> bool:
        """Can we reach the database right now? (Used by /health and the database_up metric.)"""
        try:
            with self._engine.connect() as conn:
                conn.execute(select(1))
            return True
        except Exception:  # noqa: BLE001  any failure at all means "not reachable"
            return False

    def wipe(self) -> None:
        """Delete every row. For tests that share one database; never called by the API."""
        with self._engine.begin() as conn:
            for table in reversed(db.metadata.sorted_tables):
                conn.execute(delete(table))
        self._events_saved = 0

    # ---- scenarios, events, baseline version -------------------------------

    def save(self, store: ScenarioStore) -> None:
        """Write the current state of the store, in one transaction. Called after every change."""
        rows = [
            {
                "id": sc.id,
                "name": sc.name,
                "parent_id": sc.parent_id,
                "status": sc.status,
                "changes_json": json.dumps([c.to_dict() for c in sc.changes]),
                "committed_by": sc.committed_by,
                "commit_seq": sc.commit_seq,
            }
            for sc in store.list()
        ]
        new_events = [
            {"time": e["time"], "event": e["event"], "scenario_id": e["scenario_id"], "by": e["by"], "detail": e.get("detail", "")}
            for e in store.events[self._events_saved :]
        ]
        with self._engine.begin() as conn:
            conn.execute(delete(db.scenarios))
            if rows:
                conn.execute(insert(db.scenarios), rows)
            if new_events:
                conn.execute(insert(db.events), new_events)
            self._upsert_meta(conn, "baseline_version", str(store.baseline_version))
        self._events_saved = len(store.events)

    def _upsert_meta(self, conn, key: str, value: str) -> None:
        if self.is_sqlite:
            from sqlalchemy.dialects.sqlite import insert as dialect_insert
        else:
            from sqlalchemy.dialects.postgresql import insert as dialect_insert
        stmt = dialect_insert(db.meta).values(key=key, value=value)
        conn.execute(stmt.on_conflict_do_update(index_elements=[db.meta.c.key], set_={"value": stmt.excluded.value}))

    def has_saved_state(self) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(select(func.count()).select_from(db.meta)).scalar_one() > 0

    def load_into_store(self, raw_baseline) -> ScenarioStore:
        """Rebuild a store from what was saved, on top of fresh ERP data."""
        with self._engine.connect() as conn:
            rows = conn.execute(select(db.scenarios).order_by(db.scenarios.c.id)).all()
            event_rows = conn.execute(select(db.events).order_by(db.events.c.seq)).all()
            version = conn.execute(select(db.meta.c.value).where(db.meta.c.key == "baseline_version")).scalar_one_or_none()
        scenarios = [
            Scenario(
                id=r.id,
                name=r.name,
                parent_id=r.parent_id,
                status=r.status,
                changes=[change_from_dict(d) for d in json.loads(r.changes_json)],
                committed_by=r.committed_by,
                commit_seq=r.commit_seq,
            )
            for r in rows
        ]
        events = [
            {"time": r.time, "event": r.event, "scenario_id": r.scenario_id, "by": r.by, "detail": r.detail} for r in event_rows
        ]
        return ScenarioStore.restore(raw_baseline, scenarios, events, int(version) if version else 1)

    # ---- webhooks ----------------------------------------------------------

    def add_webhook(self, webhook: WebhookRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(insert(db.webhooks), [{"id": webhook.id, "url": webhook.url, "secret": webhook.secret}])

    def list_webhooks(self) -> list[WebhookRecord]:
        with self._engine.connect() as conn:
            return [WebhookRecord(r.id, r.url, r.secret) for r in conn.execute(select(db.webhooks).order_by(db.webhooks.c.id))]

    def delete_webhook(self, webhook_id: str) -> bool:
        with self._engine.begin() as conn:
            return conn.execute(delete(db.webhooks).where(db.webhooks.c.id == webhook_id)).rowcount > 0

    # ---- incidents -----------------------------------------------------------

    def save_incident(self, incident_dict: dict) -> None:
        row = {"id": incident_dict["id"], "status": incident_dict["status"], "data_json": json.dumps(incident_dict)}
        with self._engine.begin() as conn:
            conn.execute(delete(db.incidents).where(db.incidents.c.id == row["id"]))
            conn.execute(insert(db.incidents), [row])

    def load_incidents(self) -> list[dict]:
        with self._engine.connect() as conn:
            return [json.loads(r.data_json) for r in conn.execute(select(db.incidents).order_by(db.incidents.c.id))]

    # ---- users and the security log -----------------------------------------

    def add_user(self, username: str, password_hash: str, role: str) -> None:
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    insert(db.users),
                    [{
                        "username": username, "password_hash": password_hash, "role": role, "active": True,
                        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    }],
                )
        except IntegrityError:
            raise UserExists(f"user {username!r} already exists") from None

    def get_user(self, username: str) -> UserRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(db.users).where(db.users.c.username == username)).first()
        return UserRecord(row.username, row.password_hash, row.role, bool(row.active)) if row else None

    def list_users(self) -> list[UserRecord]:
        with self._engine.connect() as conn:
            return [UserRecord(r.username, r.password_hash, r.role, bool(r.active)) for r in conn.execute(select(db.users).order_by(db.users.c.username))]

    def update_user(self, username: str, *, password_hash: str | None = None, role: str | None = None, active: bool | None = None) -> bool:
        values = {k: v for k, v in (("password_hash", password_hash), ("role", role), ("active", active)) if v is not None}
        if not values:
            return self.get_user(username) is not None
        with self._engine.begin() as conn:
            return conn.execute(update(db.users).where(db.users.c.username == username).values(**values)).rowcount > 0

    def add_security_event(self, event: str, username: str, detail: str = "") -> None:
        """Written straight away, in its own transaction: a refusal must be on record even if nothing else is saved."""
        with self._engine.begin() as conn:
            conn.execute(
                insert(db.security_events),
                [{"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, "username": username, "detail": detail}],
            )

    def list_security_events(self) -> list[dict]:
        """Newest first."""
        with self._engine.connect() as conn:
            rows = conn.execute(select(db.security_events).order_by(db.security_events.c.seq.desc())).all()
        return [{"time": r.time, "event": r.event, "username": r.username, "detail": r.detail} for r in rows]
