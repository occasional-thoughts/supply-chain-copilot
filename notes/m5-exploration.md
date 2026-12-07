# M5 exploration findings (6 Dec 2026)

Source: M5 Forecasting Accuracy, `sales_train_evaluation.csv` (days d_1 to d_1941, 2011-01-29 to 2016-05-22), `calendar.csv`, `sell_prices.csv`.
Converted to Parquet with `scripts/m5_to_parquet.py` and checked against the CSV (row counts, distinct counts, first-5-day sales identical).
All numbers below come from DuckDB queries over those files. Written BEFORE any cleaning rule, so each rule has a reason.

## What the data is

- 30,490 series = 3,049 items x 10 stores (3 states, 7 departments, 3 categories). 1,941 days each, 59,181,090 rows, 66,927,173 units.
- Calendar: 1,969 days, no gaps (the extra 28 days are the competition's test period). 282 weeks, the same in calendar and prices.
- FOODS 68.6% of units, HOUSEHOLD 22.1%, HOBBIES 9.3%.

## What is already clean

- No missing sales, no negative sales, no duplicate series, no duplicate price rows, ids are well formed.
- Prices: none missing, none zero or negative, no gaps inside an item's life (a series is priced from its launch week to the end).

## What is not what it looks like (these drive the cleaning rules)

1. Pre-launch zeros. 12,299,413 of the 59,181,090 rows (20.8%) fall in weeks before the item had a price in that store. Every one of them is a zero, and no series ever sells before its first price. 64% of series launch after the first week of the data. These zeros mean "not on sale", not "zero demand". Left in, they drag every average and make zero-demand look 68% common when it is 59.6% on days the item was actually for sale.
2. Closed days. Christmas Day in 2011 to 2015 has 11 to 20 units for ALL 30,490 series together (a normal day is about 30,000 units). No other day is below 40% of the median day. The store was closed; the zeros are not demand.
3. Prices of a few cents. 231 price rows (26 items, 9 stores) are under 0.10; item FOODS_3_007 in the Texas stores alternates between 0.05 and 0.20. 57 weekly price rises and 56 falls are above 10x. They may be real (a unit-price quirk) or a data problem; I cannot tell from the data, so they are flagged, not changed.
4. Spikes. The biggest day is 763 units (FOODS_3_090_CA_3, 2013-09-14). That series averages 177 units a day with weeks at 3 to 4 times normal, so this looks like real demand, not an error. A "20 times the mean" rule flags 8,206 series, mostly intermittent ones where the mean is tiny, so it is a poor rule. A robust rule (above the larger of 20 and 8 times the series' own median non-zero day) flags 10,775 days in 2,439 series. Flagged, not changed.
5. Demand shape on days the item was on sale: 72.7% of series are intermittent, 18.3% lumpy, 6.2% smooth, 2.8% erratic (Syntetos-Boylan classes: ADI 1.32 and CV2 0.49). A WAPE over most of these series is dominated by the few large ones; later reports must say so.

## A mistake I made and corrected

I first looked for "gaps in price weeks" using the raw `wm_yr_wk` code and found 125,841 "gaps". That was wrong: the code is year-and-week (11152 is followed by 11201), so the difference across a year end looks like a gap. With a proper sequential week index there are none.

## Decisions for the cleaning step

| Rule | Action | Why |
|---|---|---|
| Pre-launch days (no price yet) | Set sales to missing, keep a flag | Not demand |
| Closed days (day total under 1% of the median day) | Set sales to missing, keep a flag | Not demand |
| Price under 0.10 | Flag only | Cannot tell error from reality |
| Spike (above the larger of 20 and 8 x series median of non-zero days) | Flag only | Looks like real demand |

Nothing is deleted. Every change and every flag is counted in the cleaning log and in the data quality report.
