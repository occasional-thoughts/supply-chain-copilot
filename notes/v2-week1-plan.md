# Version 2, week 1: real data and a real database (plan, 6 Dec 2026)

Done when (from CHECKLIST.md): the engine runs on tens of thousands of real series and a data quality report is generated automatically.

## What I found out first (sources checked on 6 Dec 2026)

| | M5 Forecasting (Walmart unit sales) | Olist (Brazilian e-commerce orders) |
|---|---|---|
| What it is | Daily unit sales, 3,049 items in 10 US stores (about 30,000 item-store series), with calendar, events and weekly prices | About 100,000 marketplace orders 2016 to 2018: items, payments, delivery dates, reviews, 9 CSV files |
| Size | 48.0 MB zip on Zenodo (md5 86f57416a314197f40a17cc6fc60cbb4) | 126.19 MB over 9 files |
| Where | Zenodo record 10.5281/zenodo.12636070, no login. Original: Kaggle competition page (needs a login and acceptance of the competition rules) | Kaggle only; needs a Kaggle login. Only you can do that download |
| Licence as stated | Zenodo record: CC BY 4.0. Kaggle competition rules: "Data access and use: Competition Use, Academic, Non-Commercial Use", and no private sharing of data outside teams | CC BY-NC-SA 4.0: attribution, non-commercial, share-alike |
| Good for | Demand history at scale: the forecasting and "tens of thousands of series" goal | Real customer-order timing: promised vs actual delivery dates, so a real lateness pattern. It is a marketplace, not a manufacturer |

What the licences mean for this repo (my reading, not legal advice; your call):
- The two licences disagree for M5 (the Zenodo copy says CC BY 4.0, the original says academic and non-commercial). I would follow the stricter one.
- So the repository holds code and `DATA.md` only. No raw files, no Parquet files, no derived data committed. The data lives in a folder outside Git, listed in `.gitignore`.
- A portfolio project that is shown to employers is non-commercial in spirit, but do not sell or deploy a product on this data.
- README must cite the sources and licences (checklist item).

## Steps, in order, and what each needs

1. Get the files (needs your decision, below). Verify the M5 checksum.
2. Convert the CSVs to Parquet, explore them in DuckDB. Write down what I actually find BEFORE writing any cleaning rule (no guessing what is dirty).
3. Cleaning step that logs every fix (rows changed, rule, count). Rules come from step 2.
4. Map real demand onto the existing structure: BOMs and supplier lead times stay synthetic. A mapping note says which real series feeds which synthetic item.
5. PostgreSQL with Alembic migrations, in a new container for this project. Move scenario storage from SQLite.
6. `DATA.md`: real vs synthetic, field by field.
7. A data quality report generated automatically, and the forecasting evaluation run over all the real series, with the same honest WAPE table as before.

Not decided yet and worth saying plainly: the planning engine plans from customer orders and has about 40 finished items. "Runs on tens of thousands of real series" will be true for the forecasting and data-quality parts. The planner itself will still plan the synthetic structure, fed with real-shaped demand. I will say exactly that in `DATA.md`.

## Local setup facts

- Port 5432 is a Homebrew Postgres (database `mandi`) and 5433 is a Docker Postgres (`ct_postgres`, with Airflow and Metabase). Both belong to other projects. This project gets its own container (`copilot_pg`, port 5434, its own volume) built from the `postgres:16` image already on the machine.
- Python packages to add (PyPI): pandas, pyarrow, duckdb, pandera, sqlalchemy, alembic, psycopg.
- Disk: 489 GB free. M5 unzipped is a few hundred MB.
