"""Convert the M5 CSV files to Parquet with DuckDB.

The sales file is WIDE (one column per day, d_1 to d_1941). It is converted to LONG form (one row per series per day),
which is what every later step wants. Nothing is cleaned here: this step only changes the format, so that the exploration
in the next step sees the data exactly as it was released.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

SALES_FILE = "sales_train_evaluation.csv"  # days d_1 to d_1941; the "validation" file is the same data minus the last 28 days


def to_parquet(raw: Path, out: Path, sales_file: str = SALES_FILE) -> dict[str, int]:
    """Write calendar.parquet, prices.parquet, sales_long.parquet and series.parquet; return the row count of each."""
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    counts: dict[str, int] = {}

    def write(name: str, query: str) -> None:
        target = out / f"{name}.parquet"
        con.execute(f"COPY ({query}) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        counts[name] = con.execute(f"SELECT count(*) FROM read_parquet('{target}')").fetchone()[0]

    write("calendar", f"SELECT * FROM read_csv('{raw / 'calendar.csv'}', header=true, dateformat='%Y-%m-%d')")
    write("prices", f"SELECT * FROM read_csv('{raw / 'sell_prices.csv'}', header=true)")
    write(
        "series",
        f"SELECT id, item_id, dept_id, cat_id, store_id, state_id FROM read_csv('{raw / sales_file}', header=true)",
    )
    write(
        "sales_long",
        f"""
        SELECT id, CAST(substr(d, 3) AS INTEGER) AS day_no, d, CAST(sales AS INTEGER) AS sales
        FROM (UNPIVOT read_csv('{raw / sales_file}', header=true)
              ON COLUMNS('^d_[0-9]+$') INTO NAME d VALUE sales)
        """,
    )
    return counts
