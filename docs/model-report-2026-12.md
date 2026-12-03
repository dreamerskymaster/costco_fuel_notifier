# Model report — December 2026

Scope: the US gas digest (`gas_tracker.py`, `us_fuel_forecast.py`,
`price_predictor.py`, `ml_core.py`) and the USD→INR alert/brief
(`usd_inr_tracker.py`, `fx_*.py`). Mumbai, Credila and the road-trip emails keep
their layout; the Credila brief's ML card shares `fx_outlook`, so its range and
record numbers follow the fixes below (its wording is unchanged).

All numbers are walk-forward: a forecast uses only data available before the
outcome, and a model trains only on rows whose outcome had already happened.
Reproduce with `.venv/bin/python scripts/measure_models.py` (re-run 2026-12-03 on
1,280 ECB closes, 2021-12-03 → 2026-12-02; Part A's first run had one day less).

## Data used

| Series | Range | Rows |
| :--- | :--- | ---: |
| Gas daily, cheapest Norwalk (`06854`) | 2026-10-05 → 2026-12-01 | 48 graded days |
| Gas weekly, EIA PADD 1B + NY Harbor | 1997 → 2026-11-30, scored from 2008 | 986 weeks |
| USD/INR, ECB daily | 2021-12-03 → 2026-12-02 | 1,280 closes |
| USD/INR timing, monthly windows | 5 years, scored after 300 closes | 46 windows |

## Final numbers (before → after)

| Metric | Before (live) | After | Baseline |
| :--- | ---: | ---: | ---: |
| Gas daily direction | 33.3% | no direction shown ("likely flat") | 41.7% always-flat |
| Gas daily mean miss | 10.27¢ | 10.00¢ (tomorrow = today) | 10.00¢ persistence |
| Gas daily 80% range coverage | 62.5% | 79.2% (38/48) | 80% target |
| Gas weekly direction | 77.0% (986 wk) | 77.0%, passes the gate | 56.2% usual direction |
| USD/INR 2-week direction | 66% shown as "a real edge" | 59.4% (64 windows), not shown | 64.1% majority |
| USD/INR 1-month direction | shown | 58.6% (29 windows), not shown | 69.0% majority |
| USD/INR 2-week range coverage | 65.6% | 78.9% daily / 81.2% non-overlapping | 80% target |
| USD/INR 1-month range coverage | 65.6% | 78.0% daily / 75.9% non-overlapping | 80% target |
| USD/INR timing rule | +₹94.6/mo vs payday, 9 won / 6 lost | unchanged | payday |

Range coverage is measured on the origins the direction test scores (row 500 on,
mid-2024 → Nov 2026): 640 daily / 64 non-overlapping 2-week windows, 628 / 29 for
1 month. With 29 windows the 1-month figure is ±8 points.

## Part A — before the changes

### 1. Gas daily: tomorrow's cheapest Norwalk price

Recorded in `data/predictions.csv` (what the email actually showed):

| Metric | Model | Baseline | Verdict |
| :--- | ---: | ---: | :--- |
| Direction accuracy | **33.3%** | 41.7% ("always flat") | worse than doing nothing |
| Mean absolute error | **10.27¢** | 10.00¢ ("tomorrow = today") | did not beat persistence |
| 80% range coverage | **62.5%** | 80% target | under-covers badly |

Why it fails: since 2026-10-30 prices posted more than 12 h before the fetch are
hidden, so on days when the cheap stations have not posted, the "cheapest
Norwalk" price is a dearer station. That makes 20–70¢ one-day swings that are
coverage changes, not market moves, and no daily direction model can call them.

### 2. Gas weekly ML outlook

| Metric | Model | Baseline |
| :--- | ---: | ---: |
| Direction accuracy | **77.0%** | 56.2% |
| Brier skill vs climatology | +0.331 | 0 |

The weekly EIA/wholesale model has a real edge and is kept unchanged.

### 3. USD→INR 2-week and 1-month outlooks

As first measured (training on unresolved labels, see review item 1):

| Horizon | Windows | Direction | Majority | Margin | Old 80% range coverage |
| :--- | ---: | ---: | ---: | ---: | ---: |
| 2 weeks | 64 | 62.5% | 64.1% | −1.6 pp | 65.6% |
| 1 month | 29 | 62.1% | 69.0% | −6.9 pp | 58.6% |

The live email had printed "right 66% … vs 65% — a real edge", because the old
test only asked for Brier skill above 0.02 and any hit-rate margin.

### 4. USD→INR timing rule vs "send on payday"

| Rule | Windows | INR/month vs payday | Beat / lost | Window capture |
| :--- | ---: | ---: | ---: | ---: |
| Percentile ≥85 (deployed) | 46 | **+₹94.6** | 9 / 6 | 58.4% |
| Optimal-stopping model | 46 | −₹94.6 | 13 / 15 | 48.4% |

Payday-sending captures 51.9%. The percentile rule is kept: small but positive,
and it avoids the drift term's "wait forever" failure. Provider choice is worth
₹9–10k a transfer, so it stays first in the email.

## Part B — changes, as reviewed on 2026-12-03

Kept only if the metric improved on the same walk-forward test.

| Change | Result | Kept? |
| :--- | :--- | :--- |
| Gas daily: no direction call | equals the 41.7% flat baseline by construction | yes |
| Gas daily: 3-day median point | 10.15¢ vs 10.00¢ persistence | **no** (reverted) |
| Gas daily: nominal-90% conformal band (persistence point) | 79.2% vs 75.0% at nominal 80% | yes |
| Direction gate: ≥5 pp over the majority on ≥50 non-overlapping windows | both FX horizons fail; gas weekly passes | yes, now also on gas weekly |
| FX: walk-forward trains only on resolved labels | 2-week 62.5% → 59.4%, 1-month 62.1% → 58.6% | yes (honest record) |
| FX range: Part B trend-centred conformal (nominal 85%) | 71.7% / 73.6% daily | replaced |
| FX range: spot-centred, vol-scaled adaptive conformal | 78.9% / 78.0% daily | yes |
| FX extra features (10/44-day momentum, 20-day vol, day of month) | 2-week 62.5% vs 64.1%, 1-month 58.6% | no |

### Review findings (what was wrong in the first Part A/B)

1. **Lookahead in the FX walk-forward.** `ml_core.walk_forward` trained on `y[:t]`
   even though a 10- or 22-day label is only known 10 or 22 days later, so the
   last rows of every training set had seen prices after the forecast date. It
   now takes `horizon` and trains on rows `< t − horizon + 1`. The gas weekly
   label (next week) resolves in one row, so that record is unchanged.
2. **Gas MAE "9.29¢" was from a broken series.** `_price_series` chained the
   `actual` column across six days with no prediction (e.g. 10-26 4.25 → 10-30
   4.47), inventing moves and inflating persistence to 10.75¢. On the 48 real
   pairs the 3-day median loses (10.15¢ vs 10.00¢), so the point is today's price.
3. **FX range "82% / 80%" did not hold on the scored windows.** Part B's band was
   tuned (nominal 85%) on origins from row 500 of the price series, not the
   scored rows, and covered 72% / 74% of daily origins in the test period. It was
   also centred on the 60-day trend, i.e. a direction call in disguise. The new
   band is centred on today's rate, scaled by 20-day volatility (recent USD/INR
   daily moves are 0.40% vs 0.26% on average over 5 years), and its conformal
   level adapts after every resolved forecast (Gibbs & Candès, 2021), so coverage
   returns towards 80% when volatility shifts. Today's 2-week band is wide
   (≈ ±2.2%) because the rupee has just moved 3% in a month.
4. **The gate was not applied everywhere a direction is shown.** The gas weekly
   verdict used the old `has_edge` test. `confidence_label` and the weekly verdict
   now require `has_direction_edge`; the weekly model passes (+20.8 pp, 986 weeks).
5. The USD→INR timing card also printed an AR(1) "80% of paths" band that was
   never calibrated; Part C drops it from the email (the calibrated range is the
   only range shown).

Baselines: gas daily direction vs always "flat" (moves under 1¢), MAE vs
"tomorrow = today"; FX direction vs the majority direction over the scored
windows (taken with hindsight, which is the stricter test; the expanding
majority known at the time scores the same 64.1% / 69.0%).

## What the emails say about the models (Part C)

Each email keeps one footer line of model record (≤15 words). The longer
explanations that used to sit in the emails are in `ARCHITECTURE.md`
("Why the emails say so little").
