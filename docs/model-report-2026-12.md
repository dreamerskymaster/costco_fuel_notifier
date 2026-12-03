# Model report — December 2026

Scope: the US gas digest (`gas_tracker.py`, `us_fuel_forecast.py`,
`price_predictor.py`, `ml_core.py`) and the USD→INR alert/brief
(`usd_inr_tracker.py`, `fx_*.py`). Mumbai, Credila and the road-trip digest are
unchanged.

All numbers are walk-forward: a forecast may use only data available before the
outcome. Reproduce with `.venv\Scripts\python scripts\measure_models.py`.

## Data used

| Series | Range | Rows |
| :--- | :--- | ---: |
| Gas daily, cheapest Norwalk (`06854`) | 2026-10-05 → 2026-12-01 | 48 graded days |
| Gas weekly, EIA PADD 1B + NY Harbor | 1997 → 2026-11-30, scored from 2008 | 986 weeks |
| USD/INR, ECB daily | 2021-12-02 → 2026-12-02 | 1,281 closes |
| USD/INR timing, monthly windows | 5 years, scored after 300 closes | 46 windows |

## Part A — before the changes

### 1. Gas daily: tomorrow's cheapest Norwalk price

Recorded in `data/predictions.csv` (what the email actually showed):

| Metric | Model | Baseline | Verdict |
| :--- | ---: | ---: | :--- |
| Direction accuracy | **33.3%** | 41.7% ("always flat") | worse than doing nothing |
| Mean absolute error | **10.27¢** | 10.00¢ ("tomorrow = today") | did not beat persistence |
| 80% range coverage | **62.5%** | 80% target | under-covers badly |

Replaying the same rule over the reconstructed daily series reproduces the
range result (62.5%). The model also never called "up", so it had no way to
capture the 6–10¢ step-ups that dominate the corridor.

Why it fails: the "cheapest Norwalk" series is not a clean market price. On a
thin day only one station reports; the next day a different, cheaper station
appears. That makes 20–70¢ one-day swings that are station coverage changes, not
real moves, so a direction model fitted to the previous day is noise.

### 2. Gas weekly ML outlook

| Metric | Model | Baseline |
| :--- | ---: | ---: |
| Direction accuracy | **77.0%** | 56.2% |
| Brier skill vs climatology | +0.331 | 0 |

The weekly EIA/wholesale model has a real edge and is kept unchanged.

### 3. USD→INR 2-week and 1-month outlooks

| Horizon | Non-overlapping windows | Direction | Majority baseline | Margin | 80% range coverage |
| :--- | ---: | ---: | ---: | ---: | ---: |
| 2 weeks | 65 | 66.2% | 64.6% | +1.5 pp | 78.2% |
| 1 month | 29 | 69.0% | 72.4% | −3.4 pp | 65.7% |

Neither horizon beats its baseline by the 5-point margin the email needs, and
the 1-month range misses a quarter of outcomes.

### 4. USD→INR timing rule vs "send on payday"

| Rule | Windows | INR/month vs payday | Beat / lost | Window capture |
| :--- | ---: | ---: | ---: | ---: |
| Percentile ≥85 (deployed) | 46 | **+₹94.6** | 9 / 6 | 58.4% |
| Optimal-stopping model | 46 | −₹94.6 | 13 / 15 | 48.4% |

Capture for payday-sending is 51.9%. The percentile rule is kept: it is small
but positive and avoids the drift term's "wait forever" failure. Timing remains
secondary to provider choice.

## Part B — after the changes

Every change below was kept only because it improved the same walk-forward test.

| Metric | Before | After | Kept? |
| :--- | ---: | ---: | :--- |
| Gas daily direction | 33.3% vs 41.7% flat baseline | **no direction claimed** | yes — it cannot beat "no change" |
| Gas daily MAE | 10.27¢ vs 10.00¢ persistence | **9.29¢** (3-day median point) | yes |
| Gas daily 80% range coverage | 62.5% | **79.2%** | yes |
| Gas weekly direction | 77.0% vs 56.2% | 77.0% vs 56.2% | kept unchanged |
| USD/INR 2-week direction | 66.2% vs 64.6% (+1.5 pp) | not shown (gate: +5 pp / 50 windows) | dropped |
| USD/INR 1-month direction | 69.0% vs 72.4% (−3.4 pp, 29 windows) | not shown (gate fails twice) | dropped |
| USD/INR 2-week range coverage | 78.2% | **82.1%** | yes |
| USD/INR 1-month range coverage | 65.7% | **80.0%** | yes |
| USD/INR timing rule | +₹94.6/mo percentile; −₹94.6/mo model | unchanged | kept |

What changed:

1. **Gas range.** Split-conformal band on recent absolute residuals, nominal 90%
   because the live 80% band under-covered at 62.5% (fat-tailed step moves). The
   minimum half-range rose from 2¢ to 2¢ with a 10¢ prior until 10 days are graded.
2. **Gas daily point.** Median of the last three daily cheapest-Norwalk prices,
   not just today. The series is a station-coverage artefact on thin days; the
   median cut the miss to 9.29¢.
3. **Gas daily direction.** Removed. The email says "likely flat" and carries only
   the calibrated range.
4. **Gas weekly.** Kept: nothing tried beat 77.0% vs 56.2%.
5. **USD/INR direction gate.** `ml_core.has_direction_edge` requires ≥5 points over
   ≥50 non-overlapping windows. Both horizons fail, so the brief shows only the
   range and "no reliable direction".
6. **USD/INR range.** Trend-centred split-conformal band (`RANGE_QUANTILE=0.85`)
   replaces the spot-centred 10/90 quartiles.
7. **Extra FX features tried and dropped.** 10/44-day momentum, 20-day volatility
   and day-of-month: 2-week margin stayed at +1.5 pp and 1-month got worse
   (−6.9 pp), so they were not added.
