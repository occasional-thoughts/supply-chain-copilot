# Walkthrough: Version 2, week 1 (real data and a real database)

Read the code in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes.

## 1. Get the data and check it is what you think it is
`DATA.md`, `notes/v2-week1-plan.md`. The licences of M5 disagree (Zenodo says CC BY 4.0, Kaggle's rules say academic and non-commercial), so the project follows the stricter one and keeps the data out of the repository. The zip was verified against its published md5 before it was opened.

## 2. Convert and explore
`src/copilot/realdata/m5.py`, `notes/m5-exploration.md`. The sales file is wide (one column per day); DuckDB's UNPIVOT turns it into one row per series per day. The Parquet files were checked against the CSV (row counts, distinct counts, a sum). The notes were written BEFORE the cleaning rules: every rule has a reason found in the data.

## 3. Cleaning that logs what it does
`src/copilot/realdata/clean.py`, `src/copilot/realdata/quality.py`, `docs/data-quality-report.md`.
- Checks (is the data well formed?) are separate from rules (what we change or flag). A failed error-level check stops the run.
- Pre-launch days and closed days become missing, not zero: a zero there is not demand.
- Low prices and spikes are only flagged: the data cannot tell an error from reality.
- `sales_raw` is kept next to `sales`, and the units removed are counted, so the totals reconcile (66,927,173 raw, 66,927,095 after).

## 4. Forecasting on 24,119 real series
`src/copilot/realdata/weekly.py`, `scripts/m5_forecast_eval.py`, `docs/m5-forecast-eval.md`. The same backtest as the synthetic run. Series need 156 weeks (Holt-Winters needs two years before the first test point).

## 5. Real demand on the synthetic supply chain
`src/copilot/realdata/mapping.py`, `generate_dataset(real_demand=...)`, `scripts/run_real_demand_demo.py`. Only demand is real. The random stream is consumed the same way, so suppliers, BOM and stock are identical to the synthetic run.

## 6. PostgreSQL and migrations
`src/copilot/api/db.py` (tables), `src/copilot/api/repository.py` (SQLite and PostgreSQL with the same code), `migrations/` (Alembic), `docker-compose.yml`, `src/copilot/api/dbcopy.py` (copy SQLite into PostgreSQL), `tests/test_database.py`, `scripts/test_on_postgres.sh`.

## Self-test questions
1. Why does an item's first priced week tell you when it was launched, and what did the data show that made this safe to rely on?
2. A zero-sales day before launch and a zero-sales day after launch look the same in the file. Why do they have to be treated differently, and what happens to the zero-sales share if you do not?
3. Why are very low prices and spikes flagged instead of removed? What would you need to see in the data to change your mind?
4. In the exploration I first "found" 125,841 price gaps. What was the mistake, and how was it caught?
5. Why is pooled WAPE over 24,119 series dominated by a few series, and why is the median series WAPE reported next to it?
6. Why is the real-demand dataset NOT the default? Name two things in the repository that still run on synthetic demand.
7. What does the Repository do if you point it at a PostgreSQL database that has not been migrated, and why is that better than creating the tables itself?
8. The copy from SQLite to PostgreSQL refuses a non-empty target and verifies afterwards. Name two ways a careless copy could lose or corrupt data.
9. After copying rows with their own sequence numbers, why does the script move the PostgreSQL sequence, and what would break without it?
