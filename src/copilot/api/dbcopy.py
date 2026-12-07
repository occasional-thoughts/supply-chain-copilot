"""Copy every row of the Copilot database from one database to another (for example SQLite to PostgreSQL).

Safe by construction: the target must already be migrated and EMPTY (nothing is ever overwritten), the copy is one
transaction (all or nothing), and afterwards every table's row count and the audit log order are compared.
"""

from __future__ import annotations

from sqlalchemy import create_engine, func, insert, select, text

from copilot.api import db
from copilot.api.repository import database_url


# Fixed statements, written out in full (not built from table names), one per table with an auto-numbered key.
_MOVE_SEQUENCE = {
    "events": "SELECT setval(pg_get_serial_sequence('events', 'seq'), (SELECT max(seq) FROM events))",
    "security_events": "SELECT setval(pg_get_serial_sequence('security_events', 'seq'), (SELECT max(seq) FROM security_events))",
}


class CopyRefused(RuntimeError):
    pass


def copy_database(source: str, target: str) -> dict[str, int]:
    """Copy all tables; return rows copied per table. Raises CopyRefused if the target has data or is not migrated."""
    src, dst = create_engine(database_url(source)), create_engine(database_url(target))
    try:
        with dst.connect() as conn:
            for table in db.metadata.sorted_tables:
                try:
                    n = conn.execute(select(func.count()).select_from(table)).scalar_one()
                except Exception as exc:
                    raise CopyRefused(f"target table {table.name!r} is not usable ({type(exc).__name__}); run alembic upgrade head") from None
                if n:
                    raise CopyRefused(f"target table {table.name!r} already has {n} rows; refusing to mix data")
        copied: dict[str, int] = {}
        with src.connect() as read, dst.begin() as write:
            for table in db.metadata.sorted_tables:
                rows = [dict(r._mapping) for r in read.execute(select(table))]
                if rows:
                    write.execute(insert(table), rows)
                copied[table.name] = len(rows)
            if dst.dialect.name == "postgresql":
                # rows were inserted with their own seq numbers, so move each sequence past them
                for name, statement in _MOVE_SEQUENCE.items():
                    if copied.get(name):
                        write.execute(text(statement))
        # verify from a fresh connection
        with src.connect() as read, dst.connect() as check:
            for table in db.metadata.sorted_tables:
                a = read.execute(select(table).order_by(*table.primary_key.columns)).all()
                b = check.execute(select(table).order_by(*table.primary_key.columns)).all()
                if [tuple(r) for r in a] != [tuple(r) for r in b]:
                    raise CopyRefused(f"verification failed for table {table.name!r}: rows differ after the copy")
        return copied
    finally:
        src.dispose()
        dst.dispose()
