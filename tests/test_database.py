"""Tests for the database layer: migrations, the copy from SQLite, and (when PostgreSQL is available) the same on PostgreSQL.

PostgreSQL tests run only when COPILOT_TEST_DATABASE_URL is set (scripts/test_on_postgres.sh sets it).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from copilot.api import db
from copilot.api.dbcopy import CopyRefused, copy_database
from copilot.api.repository import Repository, SchemaNotMigrated
from copilot.scenarios import PortClosure, ScenarioStore

from .conftest import database_url_for_tests
from evals import truth

ROOT = Path(__file__).resolve().parent.parent
needs_postgres = pytest.mark.skipif(not database_url_for_tests(), reason="set COPILOT_TEST_DATABASE_URL (scripts/test_on_postgres.sh)")


def alembic_config(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def sqlite_url(tmp_path, name="m.db") -> str:
    return f"sqlite:///{tmp_path / name}"


def differences(url: str):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return compare_metadata(MigrationContext.configure(conn), db.metadata)
    finally:
        engine.dispose()


# ---- migrations ---------------------------------------------------------------------------------------------------


def test_the_migration_creates_exactly_the_tables_the_code_expects(tmp_path):
    url = sqlite_url(tmp_path)
    command.upgrade(alembic_config(url), "head")
    assert differences(url) == []


def test_downgrade_removes_the_tables_again(tmp_path):
    url = sqlite_url(tmp_path)
    cfg = alembic_config(url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    assert set(inspect(create_engine(url)).get_table_names()) <= {"alembic_version"}


@needs_postgres
def test_the_migration_matches_the_code_on_postgresql():
    assert differences(database_url_for_tests()) == []


@needs_postgres
def test_an_unmigrated_postgresql_database_is_refused_with_a_clear_message():
    base = database_url_for_tests().rsplit("/", 1)[0]
    admin = create_engine(base + "/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text("DROP DATABASE IF EXISTS copilot_unmigrated"))
        conn.execute(text("CREATE DATABASE copilot_unmigrated"))
    try:
        with pytest.raises(SchemaNotMigrated, match="alembic upgrade head"):
            Repository(base + "/copilot_unmigrated")
    finally:
        with admin.connect() as conn:
            conn.execute(text("DROP DATABASE IF EXISTS copilot_unmigrated"))


# ---- the repository on its own ------------------------------------------------------------------------------------


def _store_with_history():
    ds = truth.dataset()
    store = ScenarioStore(ds)
    a = store.create("closure", [PortClosure("Chennai", ds.plan_start, 10)], by="Meera")
    store.create("second", [PortClosure("Mumbai", ds.plan_start, 5)], parent_id=a.id, by="Meera")
    store.commit(a.id, "Priya")
    return ds, store


def test_save_and_load_round_trip_keeps_scenarios_events_and_baseline_version(tmp_path):
    ds, store = _store_with_history()
    repo = Repository(sqlite_url(tmp_path))
    repo.save(store)
    loaded = Repository(sqlite_url(tmp_path)).load_into_store(truth.dataset())
    assert [s.id for s in loaded.list()] == [s.id for s in store.list()]
    assert loaded.baseline_version == store.baseline_version == 2
    assert [e["event"] for e in loaded.events] == [e["event"] for e in store.events]
    assert loaded.get("SC-001").committed_by == "Priya"


@needs_postgres
def test_save_and_load_round_trip_on_postgresql():
    ds, store = _store_with_history()
    repo = Repository(database_url_for_tests())
    repo.wipe()
    repo.save(store)
    loaded = Repository(database_url_for_tests()).load_into_store(truth.dataset())
    assert [s.id for s in loaded.list()] == [s.id for s in store.list()]
    assert loaded.baseline_version == 2 and loaded.get("SC-001").committed_by == "Priya"
    repo.wipe()


# ---- copying SQLite into another database ---------------------------------------------------------------------------


def _filled_sqlite(tmp_path):
    ds, store = _store_with_history()
    repo = Repository(str(tmp_path / "source.db"))
    repo.save(store)
    from copilot.api.repository import WebhookRecord

    repo.add_webhook(WebhookRecord("WH-1", "https://example.test/hook", "s3cret"))
    repo.add_user("ann", "scrypt$hash-for-the-copy-test", "approver")
    repo.add_security_event("login_ok", "ann", "from 127.0.0.1")
    repo.save_incident({"id": "INC-001", "status": "awaiting_approval", "port": "Chennai"})
    return str(tmp_path / "source.db"), store


def test_copy_moves_every_row_and_verifies_it(tmp_path):
    source, store = _filled_sqlite(tmp_path)
    target = sqlite_url(tmp_path, "target.db")
    command.upgrade(alembic_config(target), "head")
    counts = copy_database(source, target)
    assert counts == {"scenarios": 2, "events": len(store.events), "webhooks": 1, "meta": 1, "users": 1, "security_events": 1, "incidents": 1}
    assert Repository(target).list_webhooks()[0].secret == "s3cret"
    assert Repository(target).get_user("ann").role == "approver"
    assert Repository(target).load_incidents() == [{"id": "INC-001", "status": "awaiting_approval", "port": "Chennai"}]


def test_copy_refuses_a_target_that_already_has_data(tmp_path):
    source, _ = _filled_sqlite(tmp_path)
    target = sqlite_url(tmp_path, "target.db")
    command.upgrade(alembic_config(target), "head")
    copy_database(source, target)
    with pytest.raises(CopyRefused, match="already has"):
        copy_database(source, target)


def test_copy_refuses_a_target_that_is_not_migrated(tmp_path):
    source, _ = _filled_sqlite(tmp_path)
    with pytest.raises(CopyRefused, match="alembic upgrade head"):
        copy_database(source, sqlite_url(tmp_path, "empty.db"))


@needs_postgres
def test_copy_into_postgresql_and_the_audit_log_keeps_counting(tmp_path):
    source, store = _filled_sqlite(tmp_path)
    Repository(database_url_for_tests()).wipe()
    counts = copy_database(source, database_url_for_tests())
    assert counts["scenarios"] == 2 and counts["events"] == len(store.events)
    repo = Repository(database_url_for_tests())
    loaded = repo.load_into_store(truth.dataset())
    loaded.create("after the copy", [PortClosure("Colombo", loaded.baseline.plan_start, 3)], by="Meera")
    repo.save(loaded)  # a new event gets a fresh seq: the sequence was moved past the copied rows
    assert len(Repository(database_url_for_tests()).load_into_store(truth.dataset()).events) == len(store.events) + 1
    repo.wipe()
