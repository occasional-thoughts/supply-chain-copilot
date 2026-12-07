"""statsforecast evaluation: the library baselines must agree with the project's own backtest on the same windows."""

import math
import random

import pytest

from copilot.forecasting import moving_average, naive, rolling_origin_backtest
from copilot.forecasting.sf_eval import (
    NAIVE,
    cross_validate,
    default_models,
    department_of,
    per_series_wape,
    pooled,
    share_beating,
    to_frame,
)

HORIZON, WINDOWS, STEP = 4, 5, 4


@pytest.fixture(scope="module")
def series():
    rng = random.Random(7)
    return {f"FOODS_3_{i:03d}_CA_1_evaluation": [float(max(0, round(rng.gauss(20 + i, 6)))) for _ in range(120)] for i in range(6)}


@pytest.fixture(scope="module")
def cv(series):
    return cross_validate(series, default_models(), HORIZON, WINDOWS, STEP, n_jobs=1)


def test_library_naive_and_window_average_match_the_project_backtest_exactly(series, cv):
    mine = rolling_origin_backtest(series, {"naive": naive, "moving average": moving_average}, HORIZON, WINDOWS, STEP)
    assert math.isclose(pooled(cv, NAIVE)["all"].wape, mine["naive"].wape, rel_tol=1e-9)
    assert math.isclose(pooled(cv, "window average (4 wk)")["all"].wape, mine["moving average"].wape, rel_tol=1e-9)
    assert math.isclose(pooled(cv, NAIVE)["all"].bias, mine["naive"].bias, rel_tol=1e-9)


def test_every_series_gets_every_window_and_horizon_step(series, cv):
    assert len(cv) == len(series) * WINDOWS * HORIZON
    assert cv.groupby("unique_id").size().eq(WINDOWS * HORIZON).all()


def test_forecasts_are_never_negative(cv):
    for model in default_models():
        assert (cv[model.alias] >= 0).all()


def test_a_method_that_cannot_forecast_stops_the_run_instead_of_shrinking_the_error():
    short = {"a_b_c_d_e": [float(i % 7 + 1) for i in range(40)]}
    with pytest.raises(ValueError, match="missing forecasts"):
        cross_validate(short, default_models()[2:3], HORIZON, WINDOWS, STEP, n_jobs=1)  # seasonal naive needs 52 weeks


def test_the_last_window_ends_at_the_end_of_each_series(series, cv):
    assert cv.groupby("unique_id")["ds"].max().eq(120 - 1).all()


def test_series_that_are_too_short_are_refused():
    with pytest.raises(ValueError, match="too short"):
        cross_validate({"a": [1.0] * 10}, default_models()[:1], HORIZON, WINDOWS, STEP, n_jobs=1)


def test_grouped_scores_pool_actuals_and_errors_within_each_group(series, cv):
    import pandas as pd

    groups = pd.Series({sid: ("low" if i < 3 else "high") for i, sid in enumerate(series)})
    by = pooled(cv, NAIVE, groups)
    assert set(by) == {"low", "high"}
    assert by["low"].forecasts + by["high"].forecasts == len(cv)


def test_a_series_with_no_demand_has_no_wape_and_is_left_out_of_the_comparison():
    zeros = {"a_b_c_d_e": [0.0] * 40, "b_c_d_e_f": [float(i % 5 + 1) for i in range(40)]}
    cv = cross_validate(zeros, default_models()[:2], HORIZON, WINDOWS, STEP, n_jobs=1)
    assert math.isnan(per_series_wape(cv, NAIVE)["a_b_c_d_e"])
    assert 0.0 <= share_beating(cv, "window average (4 wk)") <= 1.0


def test_department_is_read_from_the_series_id():
    assert department_of("FOODS_3_090_CA_3_evaluation") == "FOODS_3"
    assert department_of("HOBBIES_1_001_TX_2_evaluation") == "HOBBIES_1"


def test_frame_has_one_row_per_series_week():
    frame = to_frame({"a": [1.0, 2.0], "b": [3.0]})
    assert list(frame["unique_id"]) == ["a", "a", "b"] and list(frame["ds"]) == [0, 1, 0]
