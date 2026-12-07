"""Tests for forecasting methods, error measures and the backtest."""

import math

import pytest

from copilot.data import generate_dataset
from copilot.forecasting import (
    bias,
    fit_holt_winters,
    holt_winters,
    moving_average,
    naive,
    origins,
    rolling_origin_backtest,
    seasonal_naive,
    wape,
)

# ---- error measures --------------------------------------------------------


def test_wape_by_hand():
    # Errors are 2 and 5, total error 7, total demand 30 -> 7/30.
    assert wape([10, 20], [12, 15]) == pytest.approx(7 / 30)


def test_wape_is_zero_for_a_perfect_forecast():
    assert wape([5, 6, 7], [5, 6, 7]) == 0


def test_wape_is_nan_when_there_was_no_demand():
    assert math.isnan(wape([0, 0], [1, 1]))


def test_wape_rejects_mismatched_or_empty_input():
    with pytest.raises(ValueError):
        wape([1, 2], [1])
    with pytest.raises(ValueError):
        wape([], [])


def test_bias_is_positive_when_forecast_is_too_high():
    # Forecast total 30 vs actual 20 -> +50%.
    assert bias([10, 10], [15, 15]) == pytest.approx(0.5)


# ---- simple methods --------------------------------------------------------


def test_naive_repeats_the_last_value():
    assert naive([3, 8, 5], 3) == [5, 5, 5]


def test_moving_average_uses_the_last_window():
    # Last 3 values 4, 6, 8 -> mean 6.
    assert moving_average([100, 4, 6, 8], 2, window=3) == [6, 6]


def test_seasonal_naive_copies_last_season_and_wraps_around():
    history = [1, 2, 3, 4, 5, 6, 7, 8]  # period 4 -> last season is 5,6,7,8
    assert seasonal_naive(history, 6, period=4) == [5, 6, 7, 8, 5, 6]


def test_methods_refuse_too_little_history():
    with pytest.raises(ValueError):
        seasonal_naive([1, 2, 3], 2, period=4)
    with pytest.raises(ValueError):
        holt_winters([1, 2, 3, 4, 5, 6], 2, period=4)


# ---- Holt-Winters ----------------------------------------------------------


def test_holt_winters_is_exact_on_a_noiseless_repeating_pattern():
    pattern = [10, 20, 30, 40]
    history = pattern * 4  # four clean seasons, no trend
    forecast = holt_winters(history, 8, period=4, alpha=0.2, beta=0.0, gamma=0.1)
    assert forecast == pytest.approx(pattern * 2)


def test_holt_winters_is_exact_on_a_noiseless_trend_plus_season():
    # Value = 100 + 2 * t + a seasonal wiggle that sums to zero over a season.
    wiggle = [5, -3, 1, -3]
    history = [100 + 2 * t + wiggle[t % 4] for t in range(16)]
    forecast = holt_winters(history, 4, period=4, alpha=0.2, beta=0.05, gamma=0.1)
    expected = [100 + 2 * t + wiggle[t % 4] for t in range(16, 20)]
    assert forecast == pytest.approx(expected)


def test_holt_winters_never_forecasts_negative_demand():
    history = [0, 0, 0, 50] * 4
    assert all(value >= 0 for value in holt_winters(history, 8, period=4))


def test_fit_returns_values_from_the_grid():
    history = [10, 20, 30, 40] * 4
    alpha, beta, gamma = fit_holt_winters(history, period=4)
    assert 0 < alpha < 1 and 0 <= beta < 1 and 0 < gamma < 1


# ---- backtest --------------------------------------------------------------


def test_origins_end_as_late_as_the_data_allows():
    # 20 points, 4-ahead forecasts, 3 origins, 2 apart -> train sizes 12, 14, 16.
    assert origins(20, horizon=4, n_origins=3, step=2) == [12, 14, 16]


def test_origins_refuse_when_history_is_too_short():
    with pytest.raises(ValueError):
        origins(10, horizon=4, n_origins=5, step=3)


def test_backtest_on_a_constant_series_scores_zero_for_every_method():
    series = {"A": [10.0] * 30}
    methods = {"naive": naive, "ma": moving_average}
    scores = rolling_origin_backtest(series, methods, horizon=2, n_origins=3, step=2)
    assert scores["naive"].wape == 0 and scores["ma"].wape == 0


def test_backtest_never_shows_a_method_the_weeks_it_is_scored_on():
    seen_lengths = []

    def spy(history, horizon):
        seen_lengths.append(len(history))
        return [0.0] * horizon

    series = {"A": [float(i) for i in range(20)]}
    rolling_origin_backtest(series, {"spy": spy}, horizon=4, n_origins=3, step=2)
    assert seen_lengths == [12, 14, 16]  # always shorter than the 20 available points


def test_backtest_counts_scored_forecasts():
    series = {"A": [1.0] * 30, "B": [2.0] * 30}
    scores = rolling_origin_backtest(series, {"naive": naive}, horizon=2, n_origins=3, step=2)
    assert scores["naive"].forecasts_scored == 2 * 3 * 2  # items x origins x horizon


# ---- on the generated data -------------------------------------------------


def test_generated_history_covers_three_years_for_every_finished_item():
    ds = generate_dataset(seed=42)
    assert len(ds.weekly_history) == 40
    assert all(len(values) == 156 for values in ds.weekly_history.values())
    assert all(v >= 1 for values in ds.weekly_history.values() for v in values)


def test_adding_history_did_not_change_the_planning_data():
    # The earlier results in LIMITATIONS.md depend on these staying the same.
    ds = generate_dataset(seed=42)
    assert len(ds.customer_orders) == 2084


def test_all_methods_beat_zero_information_on_generated_data_and_stay_near_the_noise_floor():
    ds = generate_dataset(seed=42)
    series = {k: [float(v) for v in vals] for k, vals in ds.weekly_history.items()}
    scores = rolling_origin_backtest(
        series,
        {"naive": naive, "ma": moving_average, "hw": holt_winters},
        horizon=4,
        n_origins=4,
        step=12,
    )
    # The demand noise alone caps accuracy at roughly 15% error, so nothing can score
    # below that, and sensible methods should stay under about 30%.
    for score in scores.values():
        assert 0.15 <= score.wape <= 0.30
