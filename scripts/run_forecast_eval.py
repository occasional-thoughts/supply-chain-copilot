"""Score the forecasting methods with a rolling-origin backtest and a forward check.

Run from the project folder:
    .venv/bin/python scripts/run_forecast_eval.py

All data is synthetic. The history is built with a clean yearly seasonal wave,
which suits Holt-Winters, so these scores flatter it. Say that whenever you
quote the numbers.
"""

from collections import defaultdict
from statistics import median

from copilot.data import generate_dataset
from copilot.forecasting import (
    holt_winters,
    moving_average,
    naive,
    rolling_origin_backtest,
    seasonal_naive,
    wape,
)

METHODS = {
    "naive (last week)": naive,
    "moving average (4 wk)": moving_average,
    "seasonal naive (52 wk)": seasonal_naive,
    "holt-winters": holt_winters,
}


def main() -> None:
    ds = generate_dataset(seed=42)
    series = {k: [float(v) for v in vals] for k, vals in ds.weekly_history.items()}
    weeks = len(next(iter(series.values())))
    print(f"{len(series)} finished items, {weeks} weeks of history each")

    print("\nRolling-origin backtest: 4-week-ahead forecasts, 13 origins, 4 weeks apart")
    print(f"{'method':26s} {'WAPE':>7s} {'bias':>8s} {'median item WAPE':>18s}")
    scores = rolling_origin_backtest(series, METHODS, horizon=4, n_origins=13, step=4)
    baseline = scores["naive (last week)"].wape
    for name, score in scores.items():
        med = median(score.per_item_wape.values())
        print(f"{name:26s} {score.wape:7.3f} {score.bias:+8.3f} {med:18.3f}")
    best = min(scores.values(), key=lambda s: s.wape)
    print(f"\nscored {best.forecasts_scored} forecasts per method")
    hw = scores["holt-winters"].wape
    print(f"holt-winters vs naive baseline: {100 * (baseline - hw) / baseline:.1f}% lower error")

    # Forward check: forecast the 26 weeks the planner will actually face.
    actual = defaultdict(lambda: [0.0] * 26)
    for order in ds.customer_orders:
        week = (order.due_date - ds.plan_start).days // 7
        if 0 <= week < 26:
            actual[order.item_id][week] += order.qty
    print("\nForward check: forecast all 26 coming weeks from the full history")
    for name, method in METHODS.items():
        a, f = [], []
        for item_id, values in series.items():
            a.extend(actual[item_id])
            f.extend(method(values, 26))
        print(f"{name:26s} WAPE {wape(a, f):.3f}")


if __name__ == "__main__":
    main()
