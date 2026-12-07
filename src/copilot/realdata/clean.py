"""Clean the M5 demand data, and log everything that was changed or flagged.

Two kinds of finding are kept apart on purpose:
* CHECKS ask "is the data well formed?" (no duplicates, no negative sales, no gaps). A failed error-level check stops the
  run: the data is not what this code expects, and cleaning it anyway would hide that.
* RULES change or flag rows: days before an item was on sale and days a store was closed become MISSING (not zero),
  very low prices and spikes are only FLAGGED. Nothing is deleted, and every rule reports how many rows and units it touched.

The reasons for each rule are in notes/m5-exploration.md.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import pandera.pandas as pa

CLOSURE_SHARE = 0.01     # a day whose total sales are under 1% of the median day is a closed day
LOW_PRICE = 0.10         # prices under this are flagged
SPIKE_MIN = 20           # a spike is a day above max(SPIKE_MIN, SPIKE_MULTIPLE x the series' median non-zero day)
SPIKE_MULTIPLE = 8


class DataContractError(Exception):
    """The input data is not well formed. The message lists every failed check."""


@dataclass
class Check:
    name: str
    passed: bool
    detail: str
    level: str = "error"  # "error" stops the run, "info" is reported only


@dataclass
class RuleResult:
    rule: str
    action: str           # "set to missing" or "flagged"
    rows: int
    series: int
    units: int            # units of sales that were in the rows (what a "set to missing" removes from the totals)
    reason: str


@dataclass
class CleaningResult:
    checks: list[Check] = field(default_factory=list)
    rules: list[RuleResult] = field(default_factory=list)
    profile: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=str)


# ---- schemas for the small tables (pandera) ------------------------------------------------------------------------

SERIES_SCHEMA = pa.DataFrameSchema(
    {
        "id": pa.Column(str, unique=True, checks=pa.Check.str_matches(r"^[A-Z]+_\d+_\d+_[A-Z]{2}_\d+_evaluation$")),
        "item_id": pa.Column(str),
        "dept_id": pa.Column(str),
        "cat_id": pa.Column(str, pa.Check.isin(["FOODS", "HOUSEHOLD", "HOBBIES"])),
        "store_id": pa.Column(str),
        "state_id": pa.Column(str, pa.Check.isin(["CA", "TX", "WI"])),
    },
    strict=True,
)

CALENDAR_SCHEMA = pa.DataFrameSchema(
    {
        "date": pa.Column("datetime64[ns]", unique=True, nullable=False, coerce=True),
        "wm_yr_wk": pa.Column(int, pa.Check.ge(11101)),
        "d": pa.Column(str, unique=True, checks=pa.Check.str_matches(r"^d_\d+$")),
        "snap_CA": pa.Column(int, pa.Check.isin([0, 1])),
        "snap_TX": pa.Column(int, pa.Check.isin([0, 1])),
        "snap_WI": pa.Column(int, pa.Check.isin([0, 1])),
    },
    strict=False,
)


def _schema_check(name: str, schema: pa.DataFrameSchema, frame) -> Check:
    try:
        schema.validate(frame, lazy=True)
        return Check(name, True, f"{len(frame):,} rows match the schema")
    except pa.errors.SchemaErrors as exc:
        failures = exc.failure_cases
        return Check(name, False, f"{len(failures)} failures, e.g. {failures.head(3).to_dict('records')}")


def _connect(parquet: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for name in ("calendar", "prices", "series", "sales_long"):
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{parquet / (name + '.parquet')}')")
    return con


def _one(con, sql: str):
    return con.execute(sql).fetchone()[0]


def run_checks(con: duckdb.DuckDBPyConnection) -> list[Check]:
    """Is the data well formed? Every check is reported; the caller decides what to do with failures."""
    checks: list[Check] = []

    def add(name: str, passed: bool, detail: str, level: str = "error") -> None:
        checks.append(Check(name, bool(passed), detail, level))

    checks.append(_schema_check("series schema", SERIES_SCHEMA, con.execute("SELECT * FROM series").df()))
    checks.append(_schema_check("calendar schema", CALENDAR_SCHEMA, con.execute("SELECT * FROM calendar").df()))

    n_series, n_days = _one(con, "SELECT count(*) FROM series"), _one(con, "SELECT count(DISTINCT day_no) FROM sales_long")
    rows = _one(con, "SELECT count(*) FROM sales_long")
    add("sales has one row per series per day", rows == n_series * n_days, f"{rows:,} rows, expected {n_series:,} x {n_days:,} = {n_series * n_days:,}")
    add("every sales series is in the series table", _one(con, "SELECT count(*) FROM sales_long l ANTI JOIN series s USING(id)") == 0, "no orphan ids")
    bad = con.execute("SELECT sum((sales IS NULL)::INT), sum((sales < 0)::INT) FROM sales_long").fetchone()
    add("no missing or negative sales", bad == (0, 0), f"{bad[0]} missing, {bad[1]} negative")
    gaps = _one(con, "SELECT count(*) FROM calendar c1 JOIN calendar c2 ON c2.date = c1.date + 1 WHERE CAST(substr(c2.d, 3) AS INT) <> CAST(substr(c1.d, 3) AS INT) + 1")
    span = con.execute("SELECT max(date) - min(date) + 1, count(*) FROM calendar").fetchone()
    add("calendar has one row per day with no gaps", span[0] == span[1] and gaps == 0, f"{span[1]} rows over {span[0]} days")
    add("every sales day is in the calendar", _one(con, "SELECT count(*) FROM (SELECT DISTINCT d FROM sales_long) x ANTI JOIN calendar c USING(d)") == 0, "no unknown days")

    add("prices are positive", _one(con, "SELECT count(*) FROM prices WHERE sell_price IS NULL OR sell_price <= 0") == 0, "no missing, zero or negative prices")
    dup = _one(con, "SELECT count(*) - count(DISTINCT (store_id, item_id, wm_yr_wk)) FROM prices")
    add("no duplicate price rows", dup == 0, f"{dup} duplicates")
    add("price weeks all exist in the calendar", _one(con, "SELECT count(*) FROM (SELECT DISTINCT wm_yr_wk FROM prices) p ANTI JOIN calendar c USING(wm_yr_wk)") == 0, "no unknown weeks")
    # A series should be priced in one unbroken run of weeks (launch to the end). Gaps would mean delistings that need a rule.
    con.execute("CREATE OR REPLACE TEMP TABLE wk AS SELECT wm_yr_wk, row_number() OVER (ORDER BY wm_yr_wk) wi FROM (SELECT DISTINCT wm_yr_wk FROM calendar)")
    broken = _one(con, """
        SELECT count(DISTINCT (store_id, item_id)) FROM (
          SELECT p.store_id, p.item_id, wk.wi - lag(wk.wi) OVER (PARTITION BY p.store_id, p.item_id ORDER BY wk.wi) AS gap
          FROM prices p JOIN wk USING(wm_yr_wk)) WHERE gap > 1""")
    add("each series is priced in one unbroken run of weeks", broken == 0, f"{broken} series have a gap in their price history")
    return checks


def clean(parquet: Path, out: Path, memory_limit: str = "8GB") -> CleaningResult:
    """Run the checks, apply the rules, write demand_clean.parquet and cleaning_log.json into `out`."""
    out.mkdir(parents=True, exist_ok=True)
    con = _connect(parquet)
    con.execute(f"PRAGMA memory_limit='{memory_limit}'")
    con.execute(f"PRAGMA temp_directory='{out / 'duckdb_tmp'}'")
    result = CleaningResult(checks=run_checks(con))
    failed = [c for c in result.checks if c.level == "error" and not c.passed]
    if failed:
        raise DataContractError("input data failed checks: " + "; ".join(f"{c.name} ({c.detail})" for c in failed))

    con.execute("""
        CREATE TABLE demand AS
        SELECT s.id, s.item_id, s.store_id, s.dept_id, s.cat_id, l.day_no, cal.date, cal.wm_yr_wk,
               l.sales AS sales_raw, pr.sell_price
        FROM sales_long l
        JOIN series s USING(id)
        JOIN calendar cal ON cal.d = l.d
        LEFT JOIN prices pr ON pr.store_id = s.store_id AND pr.item_id = s.item_id AND pr.wm_yr_wk = cal.wm_yr_wk
    """)
    con.execute("CREATE TABLE launch AS SELECT id, min(day_no) FILTER (WHERE sell_price IS NOT NULL) AS first_priced FROM demand GROUP BY id")
    con.execute(f"""
        CREATE TABLE closed AS
        WITH t AS (SELECT day_no, sum(sales_raw) AS total FROM demand GROUP BY day_no), m AS (SELECT median(total) AS med FROM t)
        SELECT day_no FROM t, m WHERE total < {CLOSURE_SHARE} * m.med""")
    con.execute("""
        CREATE TABLE stage1 AS
        SELECT d.*, (d.day_no < coalesce(l.first_priced, 1000000)) AS is_prelaunch,
               (c.day_no IS NOT NULL) AS is_closed
        FROM demand d JOIN launch l USING(id) LEFT JOIN closed c USING(day_no)""")
    con.execute("DROP TABLE demand")
    con.execute("""
        CREATE TABLE stage2 AS
        SELECT *, CASE WHEN is_prelaunch OR is_closed THEN NULL ELSE sales_raw END AS sales FROM stage1""")
    con.execute("DROP TABLE stage1")
    con.execute(f"""
        CREATE TABLE med AS SELECT id, median(sales) FILTER (WHERE sales > 0) AS med_nonzero FROM stage2 GROUP BY id""")
    con.execute(f"""
        CREATE TABLE demand_clean AS
        SELECT s.id, s.item_id, s.store_id, s.dept_id, s.cat_id, s.day_no, s.date, s.wm_yr_wk,
               s.sales, s.sales_raw, s.sell_price, s.is_prelaunch, s.is_closed,
               coalesce(s.sell_price < {LOW_PRICE}, false) AS low_price,
               coalesce(s.sales > greatest({SPIKE_MIN}, {SPIKE_MULTIPLE} * m.med_nonzero), false) AS is_spike
        FROM stage2 s JOIN med m USING(id)""")
    con.execute("DROP TABLE stage2")

    def rule(name: str, action: str, where: str, reason: str) -> None:
        r = con.execute(f"SELECT count(*), count(DISTINCT id), coalesce(sum(sales_raw), 0) FROM demand_clean WHERE {where}").fetchone()
        result.rules.append(RuleResult(name, action, int(r[0]), int(r[1]), int(r[2]), reason))

    rule("pre-launch days", "set to missing", "is_prelaunch", "the item had no price yet in that store: it was not on sale, so a zero is not demand")
    rule("closed days", "set to missing", "is_closed AND NOT is_prelaunch",
         f"all-series sales for the day were under {CLOSURE_SHARE:.0%} of a normal day: the stores were closed")
    rule("very low prices", "flagged", "low_price", f"price under {LOW_PRICE}: possibly a unit or entry problem, cannot be told from the data")
    rule("spikes", "flagged", "is_spike", f"a day above the larger of {SPIKE_MIN} and {SPIKE_MULTIPLE} x the series' median non-zero day; may be real demand")

    result.profile = _profile(con)
    con.execute(f"COPY (SELECT * FROM demand_clean ORDER BY id, day_no) TO '{out / 'demand_clean.parquet'}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    (out / "cleaning_log.json").write_text(result.to_json())
    return result


def _profile(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    p: dict[str, Any] = {}
    p["series"], p["days"], p["rows"] = con.execute("SELECT count(DISTINCT id), count(DISTINCT day_no), count(*) FROM demand_clean").fetchone()
    p["first_date"], p["last_date"] = [str(x) for x in con.execute("SELECT min(date), max(date) FROM demand_clean").fetchone()]
    p["units_raw"] = int(_one(con, "SELECT sum(sales_raw) FROM demand_clean"))
    p["units_clean"] = int(_one(con, "SELECT sum(sales) FROM demand_clean"))
    p["zero_share_raw_pct"] = round(float(_one(con, "SELECT 100.0 * avg((sales_raw = 0)::INT) FROM demand_clean")), 1)
    p["zero_share_clean_pct"] = round(float(_one(con, "SELECT 100.0 * avg((sales = 0)::INT) FILTER (WHERE sales IS NOT NULL) FROM demand_clean")), 1)
    p["missing_after_cleaning_pct"] = round(float(_one(con, "SELECT 100.0 * avg((sales IS NULL)::INT) FROM demand_clean")), 1)
    p["series_launching_after_first_day_pct"] = round(float(_one(con, "SELECT 100.0 * avg((first_priced > 1)::INT) FROM launch")), 1)
    p["closed_days"] = [str(r[0]) for r in con.execute("SELECT DISTINCT date FROM demand_clean WHERE is_closed ORDER BY 1").fetchall()]
    p["by_category"] = [
        {"category": r[0], "series": r[1], "units": int(r[2]), "share_pct": round(float(r[3]), 1)}
        for r in con.execute("""
            SELECT cat_id, count(DISTINCT id), sum(sales), 100.0 * sum(sales) / sum(sum(sales)) OVER ()
            FROM demand_clean GROUP BY 1 ORDER BY 3 DESC""").fetchall()
    ]
    classes = con.execute("""
        WITH s AS (SELECT id, count(*) AS n, count(*) FILTER (WHERE sales > 0) AS nz,
                          avg(sales) FILTER (WHERE sales > 0) AS mu, stddev_pop(sales) FILTER (WHERE sales > 0) AS sd
                   FROM demand_clean WHERE sales IS NOT NULL GROUP BY id),
             k AS (SELECT id, n * 1.0 / nz AS adi, (sd / mu) * (sd / mu) AS cv2 FROM s WHERE nz > 1)
        SELECT CASE WHEN adi < 1.32 AND cv2 < 0.49 THEN 'smooth' WHEN adi < 1.32 THEN 'erratic'
                    WHEN cv2 < 0.49 THEN 'intermittent' ELSE 'lumpy' END AS cls,
               count(*), 100.0 * count(*) / (SELECT count(*) FROM k)
        FROM k GROUP BY 1 ORDER BY 2 DESC""").fetchall()
    p["demand_classes"] = [{"class": r[0], "series": int(r[1]), "share_pct": round(float(r[2]), 1)} for r in classes]
    p["series_never_selling"] = int(_one(con, "SELECT count(*) FROM (SELECT id FROM demand_clean GROUP BY id HAVING coalesce(sum(sales), 0) = 0)"))
    return p
