# Walkthrough: forecasting (V1 step 3)

Read in this order, and explain each file out loud before moving on.

## 1. `src/copilot/forecasting/methods.py`: four ways to guess next weeks' demand

All four take `(history, horizon)` and return a list, so they can be compared fairly.
- naive: next week = last week. The baseline everything else must beat.
- moving average: the average of the last 4 weeks. Smooths out noise.
- seasonal naive: the same week last year. Uses the yearly pattern but copies its noise too.
- Holt-Winters (additive): keeps a level, a trend and a 52-week seasonal pattern, and updates them
  every week. alpha, beta and gamma say how fast each one adapts. `fit_holt_winters` tries a small grid
  of values and keeps the combination with the smallest one-step-ahead error.

Be able to explain: why the first season only sets the starting state, and why a forecast can never be negative.

## 2. `metrics.py`: WAPE and bias

WAPE = total absolute error / total demand. 0.20 means "off by 20% of demand". It copes with weeks of
tiny demand, which plain percentage error does not.

## 3. `backtest.py`: an honest test

Rolling-origin evaluation: pretend to stand at 13 points in the past, give each method only the history
before that point, forecast 4 weeks, compare with what really happened. A test checks that no method
ever sees the weeks it is scored on.

## 4. `scripts/run_forecast_eval.py`

```
.venv/bin/python scripts/run_forecast_eval.py
```

## What the numbers say (synthetic data, seed 42)

4-week-ahead WAPE: naive 0.214, moving average 0.184, seasonal naive 0.217, Holt-Winters 0.203.
Forecasting all 26 coming weeks: naive 0.245, moving average 0.228, seasonal naive 0.217, Holt-Winters 0.190.

How to read this:
- The demand is noisy by design. A forecaster that knew the true underlying demand exactly would still
  be off by about 15% (my estimate from a quick simulation). That is the floor.
- At 4 weeks the plain moving average wins, because Holt-Winters has to learn 52 seasonal values from
  only 2 to 3 years of data, which is noisy.
- At 26 weeks Holt-Winters wins clearly, because the yearly pattern matters more further out.
- So "which method is best" depends on the horizon. That is a good thing to say in the interview.
- The history is built from a clean seasonal wave, which suits these methods. Real data will be messier.

## Self-test

1. Why must a backtest never let a method see the weeks it is scored on?
2. A product sold 40, 0, 0, 40 units over four weeks. Why is WAPE better than percentage error here?
3. Why does Holt-Winters need at least two seasons of history?
4. Why can the best possible WAPE not be zero on this data?
5. If you were forecasting for a planner who orders 4 weeks ahead, which method would you choose, and what would you tell them?
