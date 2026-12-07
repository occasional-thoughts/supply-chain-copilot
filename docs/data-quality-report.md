# Data quality report

Source: M5 Forecasting Accuracy (sales_train_evaluation). Generated automatically by `scripts/m5_clean.py`; do not edit by hand.
Period: 2011-01-29 to 2016-05-22 (1,941 days). 30,490 series, 59,181,090 series-days.

## 1. Is the data well formed?

| Check | Result | Detail |
|---|---|---|
| series schema | pass | 30,490 rows match the schema |
| calendar schema | pass | 1,969 rows match the schema |
| sales has one row per series per day | pass | 59,181,090 rows, expected 30,490 x 1,941 = 59,181,090 |
| every sales series is in the series table | pass | no orphan ids |
| no missing or negative sales | pass | 0 missing, 0 negative |
| calendar has one row per day with no gaps | pass | 1969 rows over 1969 days |
| every sales day is in the calendar | pass | no unknown days |
| prices are positive | pass | no missing, zero or negative prices |
| no duplicate price rows | pass | 0 duplicates |
| price weeks all exist in the calendar | pass | no unknown weeks |
| each series is priced in one unbroken run of weeks | pass | 0 series have a gap in their price history |

An error-level failure stops the cleaning run. All checks above passed.

## 2. What the cleaning step changed or flagged

| Rule | Action | Rows | Series | Units in those rows | Why |
|---|---|---|---|---|---|
| pre-launch days | set to missing | 12,299,413 | 19,558 | 0 | the item had no price yet in that store: it was not on sale, so a zero is not demand |
| closed days | set to missing | 124,368 | 30,466 | 78 | all-series sales for the day were under 1% of a normal day: the stores were closed |
| very low prices | flagged | 1,617 | 47 | 14,770 | price under 0.1: possibly a unit or entry problem, cannot be told from the data |
| spikes | flagged | 10,775 | 2,439 | 493,959 | a day above the larger of 20 and 8 x the series' median non-zero day; may be real demand |

Closed days found: 2011-12-25, 2012-12-25, 2013-12-25, 2014-12-25, 2015-12-25.
Nothing is deleted. The original sales are kept in `sales_raw`; the cleaned column is `sales`, with missing values where the rule says the day is not demand.

## 3. What the data looks like after cleaning

- Units: 66,927,173 raw, 66,927,095 after cleaning.
- Zero-sales share: 68.0% raw, 59.5% of the days that count as demand.
- 21.0% of series-days are now missing (not on sale or store closed).
- 64.1% of series start selling after the first day of the data.
- Series that never sell: 0.

Demand shape, on days that count as demand (Syntetos-Boylan classes):

| Class | Series | Share |
|---|---|---|
| intermittent | 22,150 | 72.6% |
| lumpy | 5,564 | 18.2% |
| smooth | 1,908 | 6.3% |
| erratic | 868 | 2.8% |

Most series are intermittent or lumpy, so any accuracy measure over all series is dominated by the few high-volume ones.

By category:

| Category | Series | Units | Share |
|---|---|---|---|
| FOODS | 14,370 | 45,922,350 | 68.6% |
| HOUSEHOLD | 10,470 | 14,764,089 | 22.1% |
| HOBBIES | 5,650 | 6,240,656 | 9.3% |

## 4. What this report cannot tell you

- Whether a flagged price or spike is an error or real. They are flagged, not changed.
- Whether the store closure and launch rules are right for any other dataset: they were derived from M5.
- Anything about real supplier lead times or bills of materials: those stay synthetic (see DATA.md).
