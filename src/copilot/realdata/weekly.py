"""Weekly demand series from the cleaned M5 table, in the shape the forecasting code expects."""

from __future__ import annotations

from pathlib import Path

import duckdb

# A week counts only if all 7 calendar days are in the data and at most one of them is missing (a closed day, for example).
# The last partial week of the data and weeks before an item launched are dropped.
MIN_DAYS_WITH_DATA = 6


def weekly_series(clean_dir: Path, min_weeks: int = 1) -> tuple[dict[str, list[float]], dict[str, str]]:
    """Return ({series id: weekly units, oldest first}, {series id: category}).

    Only whole weeks from the item's launch on are kept. A series whose valid weeks are not one unbroken run is an error:
    the cleaning step is supposed to make that impossible, so this stops instead of quietly patching it.
    """
    con = duckdb.connect()
    path = clean_dir / "demand_clean.parquet"
    rows = con.execute(f"""
        WITH w AS (
            SELECT id, cat_id, wm_yr_wk, count(*) AS days, count(sales) AS days_with_data, sum(sales) AS units
            FROM read_parquet('{path}') GROUP BY id, cat_id, wm_yr_wk),
        ok AS (SELECT * FROM w WHERE days = 7 AND days_with_data >= {MIN_DAYS_WITH_DATA}),
        n AS (SELECT wm_yr_wk, row_number() OVER (ORDER BY wm_yr_wk) AS wi FROM (SELECT DISTINCT wm_yr_wk FROM ok))
        SELECT id, any_value(cat_id), list(units ORDER BY wi), max(wi) - min(wi) + 1 = count(*) AS unbroken
        FROM ok JOIN n USING(wm_yr_wk) GROUP BY id""").fetchall()
    series: dict[str, list[float]] = {}
    categories: dict[str, str] = {}
    for series_id, category, units, unbroken in rows:
        if not unbroken:
            raise ValueError(f"series {series_id} has a break in its weekly data; the cleaning step should prevent this")
        if len(units) >= min_weeks:
            series[series_id] = [float(u) for u in units]
            categories[series_id] = category
    return series, categories
