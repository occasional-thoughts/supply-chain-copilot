# Data: what is real and what is synthetic

Updated 6 Dec 2026 (Version 2, week 1). Read this before quoting any number from this project.

## Summary

| Part of the system | Real or synthetic | Source |
|---|---|---|
| Demand history and customer orders in the real-demand run | Real | M5 Forecasting Accuracy (Walmart unit sales) |
| Everything else in that run: suppliers, ports, lead times, bill of materials, stock, open purchase orders | Synthetic | `src/copilot/data/generator.py`, seed 42 |
| The default dataset (the mock ERP, the API, the agent evals, the web UI) | Entirely synthetic | the same generator |
| Forecast evaluation in `docs/m5-forecast-eval.md` | Real demand | M5, 24,119 series |
| Working-day calendar, holidays, plant capacity, hours per unit, alternate suppliers (V2 week 2) | Synthetic, invented, opt-in | `src/copilot/data/week2_features.py` |
| Library forecast evaluation in `docs/m5-statsforecast-eval.md` (V2 week 2) | Real demand | M5, the same 24,119 series |
| Olist delivery times and promises (V2 week 6) | Real | Olist Brazilian E-Commerce Public Dataset; `docs/olist-delivery-analysis.md` |
| Olist-sized lead-time slowdown on the supply chain (V2 week 6) | Size real, supply chain synthetic | `docs/olist-shock-demo.md` |

The default run of the whole system is still the all-synthetic dataset. Real demand is opt-in:
`generate_dataset(seed=42, real_demand=build_real_demand(...))`, shown in `scripts/run_real_demand_demo.py`. The mock ERP,
the agent evals and every number in `LIMITATIONS.md` before V2 week 1 are on synthetic data and say nothing about real demand.

## M5 Forecasting Accuracy

- What: daily unit sales of 3,049 items in 10 Walmart stores (CA, TX, WI), 2011-01-29 to 2016-05-22, with a calendar and weekly sell prices. 30,490 item-store series.
- Files used: `calendar.csv`, `sales_train_evaluation.csv`, `sell_prices.csv` (the zip also has `sales_train_validation.csv` and `sample_submission.csv`, not used).
- Downloaded 6 Dec 2026 from the Zenodo copy (record 10.5281/zenodo.12636070, `m5-forecasting-accuracy.zip`, 48.0 MB, md5 86f57416a314197f40a17cc6fc60cbb4, verified).
- Licence: the Zenodo record says CC BY 4.0. The original Kaggle competition rules say "Data access and use: Competition Use, Academic, Non-Commercial Use" and forbid sharing data privately outside teams. The two disagree, so this project follows the stricter one:
  **the data and anything row-level derived from it are not in this repository**; they live outside it (`COPILOT_DATA_DIR`, default `~/Downloads/supply-chain-copilot-data`). The repository holds code, aggregate counts and reports only (the data folder also has its own `.gitignore` that ignores everything in it, because your home folder is itself a git repository). Use is for learning and a non-commercial portfolio, not for a commercial product.
- Cite as: Makridakis, Spiliotis and Assimakopoulos, M5 competition (University of Nicosia, data provided by Walmart); Kaggle (2024), M5 Forecasting Accuracy dataset, Zenodo, https://doi.org/10.5281/zenodo.12636070.
- What I found and decided about it: `notes/m5-exploration.md`. What the cleaning step changed: `docs/data-quality-report.md` (generated).

### Fields

| Field | Used as | Real or changed |
|---|---|---|
| `sales` (units per series per day) | Demand | Real; days before an item was on sale and store-closed days are set to missing, not zero (the raw value is kept as `sales_raw`) |
| `sell_price` (weekly) | Used to find when an item launched; flagged when under 0.10 | Real, not changed |
| `calendar` (dates, week codes) | Weeks and closed days | Real; dates are SHIFTED in the planning run (see below) |
| Events, SNAP days | Not used yet | Real, unused |
| Store (CA_1 ... WI_3) | Used as the customer of each order | Real label, standing in for a customer |
| Item, department, category | Used to report accuracy by category | Real |

### How real demand is mapped onto the synthetic supply chain

- 40 finished products (FG-001 to FG-040) each get one M5 item-store series, chosen by a seeded random sample (seed 42) among the 4,990 series that have all 182 weeks and sell 10 to 100 units a week. That range matches the scale of the synthetic products (1.5 to 12 units a day), so stock sizing stays comparable. The sample is not picked for being easy to forecast.
- The 156 weeks before the last 26 weeks become the demand history. The last 26 weeks of real daily sales become the customer orders: one order per product per day with sales, the store as the customer.
- Dates are shifted: real week k of the window becomes `plan_start + 7k` days. The planner does not use the calendar, so this changes nothing it computes, but the dates in the planning run are not real dates.
- The suppliers, ports, lead times, bill of materials, starting stock and purchase orders are generated first and come out identical with or without real demand. A real product is not a real product of a real manufacturer; M5 sells groceries, household goods and hobby items, and the synthetic bill of materials is invented.
- The product-to-series mapping is printed by `scripts/run_real_demand_demo.py`.

## Olist (Brazilian e-commerce orders)

- What: about 100,000 real orders placed on a Brazilian marketplace, September 2016 to October 2018, with the time of each step (purchase, approval, hand-over to the carrier, delivery to the customer), the delivery date the shop promised, and the states of the seller and the customer. Parcel e-commerce, not manufacturing.
- Files used: orders, order items, customers, sellers (4 of the 9). Reviews (free text written by people), payments and geolocation are not read: they are not needed for delivery times.
- Source: the Kaggle dataset "Brazilian E-Commerce Public Dataset by Olist", the zip already in your Downloads folder (`~/Downloads/archive.zip`, dated 16 Sep 2026; the nine files add up to 126,186,995 bytes; md5 of the zip f2f3704ec08d55ef94fc2887bdc96472), unpacked on 7 Dec 2026 to `olist-raw/` in the data folder. I did not download anything.
- Licence: CC BY-NC-SA 4.0 (attribution, non-commercial, share-alike). Follow the same rule as M5: the data and anything row-level derived from it stay OUTSIDE the repository; the repository holds code and aggregate numbers only (`docs/olist-*.md`). Share-alike may also reach those aggregate reports if you publish them: if you push this repository publicly, decide deliberately what licence goes on the reports and keep the attribution line. Use is for learning and a non-commercial portfolio.
- Cite as: Olist, Brazilian E-Commerce Public Dataset by Olist (Kaggle), https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce.
- Cleaning: `scripts/olist_build.py` makes `deliveries.parquet` (one row per delivered order) and `docs/olist-data-quality-report.md` (what was excluded, with counts).
- What it is used for: how real delivery times spread and slow down (`docs/olist-delivery-analysis.md`), how well simple delivery promises hold up on orders they had not seen, and the size of a real slowdown, which `scripts/run_olist_shock.py` applies to the SYNTHETIC supply chain (`docs/olist-shock-demo.md`).
- What it must not be used to say: anything about manufacturing or ocean-freight lead times, anything after 2018, or any on-time rate for the whole shop (only delivered orders are in the table, so on-time shares come out too high).

## Synthetic data

Everything else is generated with a seed (`generate_dataset(seed=42)`): the same seed gives the same data. It has a clean yearly seasonal wave, so forecasts on it are flattered (see `LIMITATIONS.md`). Do not describe it as real in any write-up.
