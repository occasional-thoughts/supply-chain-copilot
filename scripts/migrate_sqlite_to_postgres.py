"""Copy an existing SQLite Copilot database into PostgreSQL. Usage:

    COPILOT_DATABASE_URL=postgresql+psycopg://copilot:PASSWORD@127.0.0.1:5434/copilot \\
      .venv/bin/python scripts/migrate_sqlite_to_postgres.py copilot.db

Run `alembic upgrade head` on the target first. The target must be empty. The SQLite file is only read, never changed.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from copilot.api.dbcopy import CopyRefused, copy_database  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.environ.get("COPILOT_DATABASE_URL"):
        raise SystemExit(__doc__)
    try:
        counts = copy_database(sys.argv[1], os.environ["COPILOT_DATABASE_URL"])
    except CopyRefused as exc:
        raise SystemExit(f"REFUSED: {exc}")
    for table, n in counts.items():
        print(f"{table:<10} {n:>6} rows copied")
    print("verified: every table matches the source")
