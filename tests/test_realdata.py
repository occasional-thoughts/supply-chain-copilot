"""Tests for the real-data tools (V2 week 1), on a tiny hand-made table in the same shape as M5.

The table is a FIXTURE written for these tests. It is not M5 data and says nothing about M5. A separate test runs the
tools on the real files, only if they are present and COPILOT_REAL_DATA_TESTS=1 is set (it takes about a minute).
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import duckdb
import pytest

from copilot.realdata.clean import DataContractError, clean
from copilot.realdata.m5 import to_parquet
from copilot.realdata.paths import m5_parquet, m5_raw

DAYS = 14  # two weeks: wm_yr_wk 11101 (days 1 to 7) and 11102 (days 8 to 14)

# id -> daily sales d_1..d_14
SALES = {
    # A: on sale from day 1, ordinary demand; day 8 is a closed day in every series
    "FOODS_1_001_CA_1": [10, 12, 9, 11, 10, 13, 12, 0, 11, 10, 12, 9, 10, 11],
    # B: only priced from week 2, so days 1 to 7 are pre-launch zeros
    "FOODS_1_002_CA_1": [0, 0, 0, 0, 0, 0, 0, 0, 5, 6, 4, 5, 6, 5],
    # C: priced at 5 cents in week 1 (low price) and has a spike on day 12
    "HOBBIES_1_003_TX_1": [3, 4, 2, 3, 4, 3, 2, 0, 3, 2, 3, 90, 3, 2],
}
PRICES = [  # (store, item, week, price); B has no week-1 row
    ("CA_1", "FOODS_1_001", 11101, 2.0), ("CA_1", "FOODS_1_001", 11102, 2.0),
    ("CA_1", "FOODS_1_002", 11102, 3.5),
    ("TX_1", "HOBBIES_1_003", 11101, 0.05), ("TX_1", "HOBBIES_1_003", 11102, 4.0),
]


def _write_raw(raw, sales=None, prices=None):
    raw.mkdir(parents=True, exist_ok=True)
    start = date(2011, 1, 29)
    lines = ["date,wm_yr_wk,weekday,wday,month,year,d,event_name_1,event_type_1,event_name_2,event_type_2,snap_CA,snap_TX,snap_WI"]
    for i in range(DAYS):
        day = start + timedelta(days=i)
        lines.append(f"{day.isoformat()},{11101 + i // 7},{day:%A},{i % 7 + 1},{day.month},{day.year},d_{i + 1},,,,,0,0,0")
    (raw / "calendar.csv").write_text("\n".join(lines) + "\n")
    header = "id,item_id,dept_id,cat_id,store_id,state_id," + ",".join(f"d_{i + 1}" for i in range(DAYS))
    rows = []
    for key, values in (sales or SALES).items():
        dept, num, item_no, state, store_no = key.rsplit("_", 4)
        item = f"{dept}_{num}_{item_no}"
        rows.append(f"{key}_evaluation,{item},{dept}_{num},{dept},{state}_{store_no},{state}," + ",".join(map(str, values)))
    # the id format is ITEM_STORE_evaluation, e.g. FOODS_1_001_CA_1_evaluation
    (raw / "sales_train_evaluation.csv").write_text(header + "\n" + "\n".join(rows) + "\n")
    (raw / "sell_prices.csv").write_text(
        "store_id,item_id,wm_yr_wk,sell_price\n" + "\n".join(f"{s},{i},{w},{p}" for s, i, w, p in (prices or PRICES)) + "\n"
    )


@pytest.fixture
def cleaned(tmp_path):
    raw, pq, out = tmp_path / "raw", tmp_path / "pq", tmp_path / "out"
    _write_raw(raw)
    to_parquet(raw, pq)
    result = clean(pq, out, memory_limit="1GB")
    con = duckdb.connect()
    table = con.execute(f"SELECT * FROM read_parquet('{out / 'demand_clean.parquet'}')").df()
    return result, table, out


def rule(result, name):
    return next(r for r in result.rules if r.rule == name)


def test_conversion_to_parquet_keeps_every_cell(tmp_path):
    raw, pq = tmp_path / "raw", tmp_path / "pq"
    _write_raw(raw)
    counts = to_parquet(raw, pq)
    assert counts == {"calendar": 14, "prices": 5, "series": 3, "sales_long": 42}
    total = duckdb.connect().execute(f"SELECT sum(sales) FROM read_parquet('{pq / 'sales_long.parquet'}')").fetchone()[0]
    assert total == sum(sum(v) for v in SALES.values())


def test_pre_launch_days_become_missing_not_zero(cleaned):
    result, table, _ = cleaned
    r = rule(result, "pre-launch days")
    assert (r.action, r.rows, r.series, r.units) == ("set to missing", 7, 1, 0)
    b = table[table["id"] == "FOODS_1_002_CA_1_evaluation"].sort_values("day_no")
    assert b[b["day_no"] <= 7]["sales"].isna().all() and b[b["day_no"] <= 7]["is_prelaunch"].all()
    assert (b[b["day_no"] > 7]["sales"] > 0).all()


def test_closed_days_are_found_from_the_data_and_become_missing(cleaned):
    result, table, _ = cleaned
    r = rule(result, "closed days")
    assert r.rows == 3 and r.series == 3 and r.units == 0   # day 8 in all three series (B launches on day 8, so it is not pre-launch there)
    assert result.profile["closed_days"] == ["2011-02-05"]
    assert table[table["day_no"] == 8]["sales"].isna().all()


def test_low_prices_and_spikes_are_flagged_but_not_changed(cleaned):
    result, table, _ = cleaned
    low, spike = rule(result, "very low prices"), rule(result, "spikes")
    assert (low.action, low.rows, low.series) == ("flagged", 7, 1)
    assert (spike.action, spike.rows, spike.series, spike.units) == ("flagged", 1, 1, 90)
    row = table[(table["id"] == "HOBBIES_1_003_TX_1_evaluation") & (table["day_no"] == 12)].iloc[0]
    assert row["sales"] == 90 and row["is_spike"]                       # still 90, only flagged
    assert not table[table["is_spike"]].shape[0] > 1


def test_nothing_is_lost_the_raw_sales_are_kept_and_totals_reconcile(cleaned):
    result, table, _ = cleaned
    assert table["sales_raw"].sum() == sum(sum(v) for v in SALES.values())
    assert result.profile["units_raw"] == result.profile["units_clean"] + sum(r.units for r in result.rules if r.action == "set to missing")
    assert len(table) == 42


def test_the_cleaning_log_is_written(cleaned):
    _, _, out = cleaned
    import json

    log = json.loads((out / "cleaning_log.json").read_text())
    assert [r["rule"] for r in log["rules"]] == ["pre-launch days", "closed days", "very low prices", "spikes"]
    assert all(c["passed"] for c in log["checks"])


@pytest.mark.parametrize(
    "what, sales, prices, failing",
    [
        ("negative sales", {**SALES, "FOODS_1_001_CA_1": [-1] + SALES["FOODS_1_001_CA_1"][1:]}, None, "no missing or negative sales"),
        ("duplicate price rows", None, PRICES + [PRICES[0]], "no duplicate price rows"),
        ("zero price", None, PRICES[:-1] + [("TX_1", "HOBBIES_1_003", 11102, 0.0)], "prices are positive"),
        ("a price week outside the calendar", None, [p for p in PRICES if p[:3] != ("TX_1", "HOBBIES_1_003", 11101)] + [("TX_1", "HOBBIES_1_003", 11103, 4.0)],
         "price weeks all exist in the calendar"),
    ],
)
def test_malformed_input_stops_the_run_and_names_the_failed_check(tmp_path, what, sales, prices, failing):
    raw, pq = tmp_path / "raw", tmp_path / "pq"
    _write_raw(raw, sales=sales, prices=prices)
    to_parquet(raw, pq)
    with pytest.raises(DataContractError) as err:
        clean(pq, tmp_path / "out", memory_limit="1GB")
    assert failing in str(err.value)


@pytest.mark.skipif(
    os.environ.get("COPILOT_REAL_DATA_TESTS") != "1" or not (m5_parquet() / "sales_long.parquet").exists(),
    reason="runs on the real M5 files only when COPILOT_REAL_DATA_TESTS=1 and the Parquet files exist",
)
def test_real_m5_numbers_match_the_exploration_notes(tmp_path):
    result = clean(m5_parquet(), tmp_path)
    assert all(c.passed for c in result.checks)
    assert rule(result, "pre-launch days").rows == 12_299_413          # notes/m5-exploration.md
    assert result.profile["series"] == 30_490 and result.profile["rows"] == 59_181_090
    assert rule(result, "closed days").units < 100
    assert result.profile["closed_days"] == ["2011-12-25", "2012-12-25", "2013-12-25", "2014-12-25", "2015-12-25"]


# ---- mapping real demand onto the synthetic supply chain ----------------------------------------------------------------

WEEKS = 200


def _write_clean_fixture(path, n_normal=60):
    """A cleaned-demand table in the shape clean() writes, for 60 ordinary series plus 2 that must be rejected.
    FIXTURE data: deterministic pseudo-demand, not M5."""
    import random

    rng = random.Random(7)
    start = date(2011, 1, 29)
    rows = []
    for k in range(n_normal + 2):
        sid = f"FOODS_1_{k:03d}_CA_{k % 3 + 1}_evaluation"
        store = f"CA_{k % 3 + 1}"
        level = {n_normal: 0.2, n_normal + 1: 4.0}.get(k, 3.0 + (k % 7))   # k == n_normal is far too low, k == n_normal+1 is too short
        for day in range(WEEKS * 7):
            launched = not (k == n_normal + 1 and day < 40 * 7)             # launches 40 weeks in: only 160 valid weeks
            units = None if not launched else (0 if rng.random() < 0.35 else rng.randint(1, int(level * 2) + 1))
            rows.append((sid, "FOODS", store, day + 1, start + timedelta(days=day), 11101 + day // 7, units))
    con = duckdb.connect()
    con.execute("CREATE TABLE d (id VARCHAR, cat_id VARCHAR, store_id VARCHAR, day_no INTEGER, date DATE, wm_yr_wk INTEGER, sales INTEGER)")
    con.executemany("INSERT INTO d VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"COPY d TO '{path / 'demand_clean.parquet'}' (FORMAT PARQUET)")


@pytest.fixture(scope="module")
def clean_fixture(tmp_path_factory):
    path = tmp_path_factory.mktemp("clean_fixture")
    _write_clean_fixture(path)
    return path


def test_weekly_series_keep_whole_weeks_from_launch_only(clean_fixture):
    from copilot.realdata.weekly import weekly_series

    series, categories = weekly_series(clean_fixture)
    assert len(series["FOODS_1_000_CA_1_evaluation"]) == WEEKS
    assert len(series["FOODS_1_061_CA_2_evaluation"]) == WEEKS - 40       # weeks before launch are dropped, not zero-filled
    assert categories["FOODS_1_000_CA_1_evaluation"] == "FOODS"


def test_the_sample_is_reproducible_and_skips_series_that_are_too_short_or_too_small(clean_fixture):
    from copilot.realdata.mapping import build_real_demand

    a, b = build_real_demand(clean_fixture, n=40, seed=42), build_real_demand(clean_fixture, n=40, seed=42)
    assert a.series_ids == b.series_ids and len(a.series_ids) == 40
    assert a.eligible == 60                                                # the too-small and the too-short series are not eligible
    assert not any(s.startswith(("FOODS_1_060", "FOODS_1_061")) for s in a.series_ids)
    assert build_real_demand(clean_fixture, n=40, seed=43).series_ids != a.series_ids
    assert all(len(h) == 156 for h in a.history) and all(len(d) == 26 * 7 for d in a.daily)


def test_real_orders_conserve_the_real_units_and_use_stores_as_customers(clean_fixture):
    from copilot.realdata.mapping import build_real_demand, orders_from_real_demand

    real = build_real_demand(clean_fixture)
    plan_start = date(2027, 1, 4)
    orders = orders_from_real_demand(real, plan_start)
    for n, units in enumerate(real.daily, start=1):
        mine = [o for o in orders if o.item_id == f"FG-{n:03d}"]
        assert sum(o.qty for o in mine) == sum(units)                      # nothing lost, nothing invented
        assert {o.customer for o in mine} == {real.stores[n - 1]}
    assert min(o.due_date for o in orders) >= plan_start + timedelta(days=5)


def test_a_dataset_with_real_demand_keeps_the_synthetic_structure_and_the_planner_runs_on_it(clean_fixture):
    from copilot.data import generate_dataset
    from copilot.planning import plan
    from copilot.realdata.mapping import build_real_demand

    real = build_real_demand(clean_fixture)
    synthetic, mixed = generate_dataset(seed=42), generate_dataset(seed=42, real_demand=real)
    assert mixed.suppliers == synthetic.suppliers and mixed.items.keys() == synthetic.items.keys()
    assert mixed.bom == synthetic.bom
    assert mixed.weekly_history["FG-001"] == real.history[0] and mixed.weekly_history != synthetic.weekly_history
    assert {o.customer for o in mixed.customer_orders} <= {"CA_1", "CA_2", "CA_3"}
    kpis = plan(mixed).kpis()
    assert 0 <= kpis["on_time_rate"] <= 1 and kpis["orders_late"] >= 0


def test_real_demand_with_the_wrong_number_of_products_is_refused(clean_fixture):
    from copilot.data import generate_dataset
    from copilot.realdata.mapping import build_real_demand

    with pytest.raises(ValueError, match="finished products"):
        generate_dataset(seed=42, n_finished=30, real_demand=build_real_demand(clean_fixture, n=40))
