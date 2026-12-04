# Architecture & System Maintenance Guide

## System Overview

The **Costco & Fuel Price Notifier** is an automated dual-pipeline system designed to monitor fuel prices across specified commute corridors in the US and India, log price trends to Google Sheets, optimize credit card cashback/waiver rules, and deliver daily HTML email digests.

```
                          ┌──────────────────────────┐
                          │    GitHub Actions Cron   │
                          └────────────┬─────────────┘
                                       │
        ┌──────────────────────────────┼──────────────────────────────┐
        ▼                              ▼                              ▼
┌────────────────┐           ┌────────────────────┐        ┌────────────────────┐
│ gas_tracker.py │           │mumbai_gas_tracker  │        │ usd_inr_tracker.py │
│  (US Pipeline) │           │  (Mumbai Pipeline) │        │ (USD→INR Pipeline) │
└───────┬────────┘           └─────────┬──────────┘        └─────────┬──────────┘
        │                              │                             │
  ┌─────┼─────┐                        │            ┌────────────────┼────────────────┐
  ▼     ▼     ▼                        ▼            ▼                ▼                ▼
┌──────┐┌──────┐┌──────┐          ┌────────┐  ┌───────────┐   ┌───────────┐   ┌──────────────┐
│GasBud││Google││ SMTP │          │  SMTP  │  │Frankfurter│   │   Wise    │   │ fx_signals + │
│GraphQL││Sheets││Mailer│         │ Mailer │  │ /Yahoo/ER │   │Comparison │   │ fx_backtest  │
└──────┘└──────┘└──┬───┘          └───┬────┘  └─────┬─────┘   └─────┬─────┘   └──────┬───────┘
                   │                  │             └─────────┬─────┴────────────────┘
                   ▼                  ▼                       ▼
            📬 US Digest      📬 Mumbai Digest          ┌────────────┐
                                                        │SMTP Mailer │
                                                        └─────┬──────┘
                                                              ▼
                                                   📬 Remittance Brief / ⚡ Alert
                                                              │
                                                              ▼
                                              data/history.csv + data/state.json
                                                    (committed by CI)
```

---

## 1. US Pipeline Architecture (`gas_tracker.py`)

- **Target Route**: Norwalk, CT (`06854`) → Stamford, CT (`06901`) → New Rochelle, NY (`10801`) → Teterboro, NJ (`07608`) → Jersey City, NJ (`07306` / 850 Westside Ave) → Bayonne, NJ (`07002` / Costco). *Milford, CT (`06460`) removed.*
- **Scraper Engine & Arbitrage**:
  - Fetches GasBuddy CSRF token (`window.gbcsrf`) from `https://www.gasbuddy.com/home` using browser User-Agent headers.
  - Executes GraphQL queries (`LocationBySearchTerm`) against `https://www.gasbuddy.com/graphql`.
  - Filters stale prices (> 12 hours) with warning flags (`⚠️ Stale >12h`).
  - Builds a Google Maps search link (and a Waze link, kept in the snapshot/dashboard data) for every station; the email shows one Maps link per station.
  - Automatically activates **Friday Pre-Departure (Norwalk → Jersey City)** and **Sunday Pre-Return (Jersey City → Norwalk)** alerts, whose headline carries the one toll-free / toll-minimised route link.

- **Google Sheets Trend Logger**:
  - Authenticates via GCP Service Account key (`GCP_SERVICE_ACCOUNT` secret or `service_account.json`).
  - Appends daily cheapest station row `[YYYY-MM-DD, Name, ZIP, Price]` to spreadsheet `Fuel Trends`.
- **Vehicle Profile & Range**:
  - **Volkswagen Passat (2013 SE)**: 18.5 gal tank, 31 mpg highway (~573 miles range).
  - Recommended cold tyre pressure: **34 PSI** (front & rear normal) / **38 PSI** (highway loaded).
  - Round trip is ~120 miles, allowing 4+ trips per tank without needing CT fuel.
- **Non-Toll Route Optimization**:
  - Friday (Norwalk → Jersey City): 100% Toll-Free ($0.00) via Merritt Pkwy (CT-15) + GWB (Westbound Free) + US-1&9 South.
  - Sunday (Jersey City → Norwalk): Toll-Minimized via US-1&9 North + GWB Eastbound ($13.38 off-peak NY E-ZPass) + Hutchinson/Merritt Pkwy North.
- **Credit Card Reward Optimization Rules**:
  - **Costco Gas**: Citi Costco Anywhere Visa (4% cash back; Visa only accepted).
  - **Standalone Gas (CITGO, Shell, Mobil, Speedway, etc.)**: Citi Costco Visa (4%) or Amex Blue Cash Preferred (3%).
  - **Supermarket Gas (Stop & Shop)**: Excluded from 4%/3% bonus categories by MCC rules (1% base reward).

---

## 2. Mumbai Pipeline Architecture (`mumbai_gas_tracker.py`)

- **Target Corridor**: Versova → Andheri West → JVLR → Powai → Airoli → Ghansoli (Navi Mumbai commute).
- **Station Database & Route Coverage**:
  - 12 key fuel stations across IOCL, BPCL, HPCL, and Shell.
  - Supports Petrol variants (Regular 91, Speed 95, Power 95, Shell V-Power) and Diesel.
- **Sorting & Formatting Logic**:
  - **Dual Sorting**: Petrol section sorted lowest to highest price, followed by Diesel section sorted lowest to highest price.
  - **Visual Distinction**: Diesel prices highlighted in **Purple (`#6b21a8`)**.
  - **Tyre Care Indicators**: Distinguishes stations with Nitrogen inflation (`🎈 Nitrogen`) vs Air (`💨 Air Only`).
- **Vehicle Profile Care Card**:
  - Customized for **Hyundai Venue (2019 Model)**.
  - Recommended cold tyre pressure: **33 PSI** (front & rear).
  - Full tank cost calculation based on 45L fuel tank capacity.
- **Credit Card Surcharge Waiver Engine**:
  - **Dad's Cards (`DAD_CARDS`, `recommend_card()`)**:
    - **HDFC Regalia**: 1% waiver on ₹400 – ₹5,000 (max ₹500/cycle cap) recommended for full tanks (~₹4,600+).
    - **Amazon Pay ICICI**: 1% waiver on ₹400 – ₹4,000 (uncapped) for partial fills / top-ups ≤ ₹4,000.
    - **HSBC RuPay & Mastercard Debit**: Excluded (no fuel waiver; 0% reward points on fuel).
  - Saves 1% surcharge fee + 18% GST on surcharge fee.
  - Explains 0% reward point accumulation on fuel MCC transactions per RBI / bank rules.

---

## 3. USD→INR Remittance Pipeline (`usd_inr_tracker.py`)

- **Purpose**: decide how to send ~$3,000/month to India around the 15th, with ~14 days of flexibility before a forced send.
- **Modules**: `fx_data.py` (network I/O, disk cache, source fallbacks), `fx_signals.py` (model + verdict), `fx_providers.py` (all-in cost ranking, markup drift), `fx_backtest.py` (walk-forward validation), `fx_config.py` (env parsing).
- **Modes**: `--mode digest` (daily email), `--mode alert` (silent unless triggered), `--mode dry-run` (writes `preview.html`, sends nothing).

### 3.1 What the backtest settled

Walk-forward over **45 monthly send windows** (5y ECB daily data, no lookahead, forced send at the deadline), on a $3,000 transfer:

| Strategy | vs payday-send | INR/month | Window capture |
| :--- | ---: | ---: | ---: |
| Send on payday (baseline) | — | — | 51% |
| Optimal-stopping model rule | −0.019% | −49 | 48% |
| **Percentile ≥85 rule (deployed)** | **+0.056%** | **+142** | **58%** |
| Perfect hindsight (upper bound) | +0.439% | +1,163 | 100% |

Timing is near worthless at this size — even a crystal ball is worth ~₹1,163/month, and the deployed rule's edge is not statistically significant (t ≈ 1.25). Provider selection, by contrast, is a **certain ₹9,000–10,000 spread** between best and worst on a single transfer. The email is ordered accordingly: provider first, timing second with its own track record printed beside the verdict.

### 3.2 The model

`log S_t = a + b·t + x_t`, with `x_t = φ·x_(t−1) + e_t`.

- `b·t` carries structural depreciation; `x_t` carries the reverting part, which is what makes a *level* informative at all.
- Forecasts anchor on today's close and apply increments: `log S_(T+h) = log S_T + b·h + (φ^h − 1)·x_T`. **Invariant: horizon 0 must reproduce spot exactly**, and the reservation rate at `days_left = 0` must equal spot. Rebuilding the trend line from `intercept + slope·t` instead silently misplaces the level by ~7%, because the residual was fitted against the unshrunk slope.
- The reservation rate is backward induction over the remaining window under CRRA utility. It is **reported, not obeyed**: its drift term always argues for waiting in a depreciating currency, which would recommend holding a rate already beating 90% of the year.
- `DRIFT_SHRINK` (default 0.5) halves the fitted trend. Without it, years of depreciation extrapolate into "wait forever".

### 3.3 Data sources and degradation

| Source | Used for | Notes |
| :--- | :--- | :--- |
| Frankfurter (ECB) | Daily history | **Primary**. Official reference rates, no key, no throttling, 7+ years |
| Yahoo Finance | Intraday spot, DXY/Brent/Nifty | Fresher but rate-limits by IP; 429s are routine |
| open.er-api.com | Spot fallback | Key-less, daily |
| Wise Comparison API | Provider rates and fees | Public; returns competitors' quotes too |

History has three independent paths (Frankfurter → Yahoo → on-disk cache) and spot falls back to the daily reference, so only a total failure of everything aborts a run. Context markers (DXY/Brent/Nifty) are Yahoo-only and make a **single** attempt — they explain the level rather than feeding the model, and retrying them three times at 6s backoff cost ~2 minutes per run.

### 3.4 Alerting

Fires on: level above `ALERT_PERCENTILE` (default 85th), a new 52-week high, the deadline arriving, or a provider's promotional spread visibly expiring. `ALERT_COOLDOWN_DAYS` (default 3) stops a sustained good level from mailing every three hours; the deadline overrides the cooldown.

---

### 3.5 Why the emails say so little (Dec 2026)

Ajith asked to "reduce the amount of explanation in the emails", so the US gas
digest and the USD→INR brief now carry only decisions and numbers. What they used
to explain lives here and in `AGENTS.md`:

- **Gas digest** = headline (why this email), best NJ fill (net price, card, best
  CT price, saving per 18.5-gal tank), next week's EIA call in ¢/gal, "Tomorrow
  (Norwalk): ~$x (80% range)", the five cheapest stations with one Maps link each,
  and one footer line with each model's record. Route steps, tyre pressure, vehicle
  range and card rules are in `AGENTS.md`; the weekly model is described at the top
  of `us_fuel_forecast.py`, the daily one in `price_predictor.py`.
- **Daily price call**: "tomorrow = today" with no direction. Nothing tested beats it
  (a 3-day median missed by 10.15¢ vs 10.00¢ over 48 graded days; the old model's
  direction calls were right 33% vs 42% for always "flat"). The 80% range is a
  split-conformal band at nominal 90% on the last 30 residuals, because the
  cheapest-listed price jumps 20–70¢ on days the cheap stations' posts are hidden as
  old; it covered 79% walk-forward.
- **USD→INR brief** = best provider and what it lands on $3,000 (best of N, worst),
  the switch gain if `CURRENT_PROVIDER` is not the best, HOLD/SEND with the level
  the rule waits for (the 85th percentile of the last 12 months), deadline and
  business days left, policy dates inside the window, the calibrated 2-week range,
  the top five providers, and one footer line. The order is the 3.1 finding:
  provider choice is certain money, timing is not.
- **Ranges and direction (`fx_outlook.py`)**: the 2-week/1-month band is centred on
  today's rate, scaled by 20-day volatility and calibrated by adaptive conformal
  inference (79% of 2-week and 78% of 1-month outcomes walk-forward). A direction or probability is printed
  only when `ml_core.has_direction_edge` passes: at least 5 points better than always
  guessing the usual direction over at least 50 non-overlapping windows. USD/INR
  fails at both horizons (59% vs 64%, 59% vs 69%); the gas weekly model passes (77%
  vs 56% over 986 weeks). Full numbers: `docs/model-report-2026-12.md`.
- **Dropped from the FX email**: model internals (trend, AR(1) φ, half-life — see
  3.2), the 52-week bar and percentile table, the DXY/Brent/Nifty card (a stronger
  dollar and dearer crude push USD/INR up; context only, not a model input), the
  uncalibrated AR(1) "80% of paths" band, and the "All-in" definition (total cost
  vs a zero-fee mid-market transfer; quotes are Wise's comparison feed, so confirm
  in the app before sending).

Previews of both emails, before and after, are in `docs/previews/`
(`scripts/preview_emails.py` regenerates them without sending anything).

---

## 4. Email Engine & Dispatcher

- **Library**: Built-in Python `smtplib` and `email.mime` (no external API keys required).
- **Transport**: Standard SMTP over TLS via `smtp.gmail.com:587`.
- **Mobile & Web Responsive CSS**:
  - Container width constrained (`max-width: 600px`).
  - Action buttons styled with `display: inline-block; white-space: nowrap;` to prevent text-wrapping or emoji breaks on iOS/Android mail clients.
- **Recipient Routing**:
  - US pipeline sends to `RECEIVER_EMAIL`.
  - Mumbai pipeline sends to `MUMBAI_RECEIVER_EMAIL` (supports multiple comma-separated addresses).

---

## 5. Quotas, Safety Limits & Performance

| Service | Quota / Limit | Project Usage | Safety Status |
| :--- | :--- | :--- | :--- |
| **GasBuddy Scraper** | ~20 req/min (Cloudflare) | 4 req/run | 🟢 Safe |
| **Google Sheets API** | 60 write req/min | 1 write/run | 🟢 Safe |
| **SMTP Delivery** | 500 emails/day (Gmail limit) | 1-2 emails/day | 🟢 Safe |
| **GitHub Actions** | 2,000 free min/month | ~65 min/month | 🟢 Safe |
| **Frankfurter (ECB)** | no published limit | 1 req/run | 🟢 Safe |
| **Yahoo Finance** | throttles by IP, undocumented | up to 4 req/run | 🟡 429s routine, handled |
| **Wise Comparison API** | no published limit | 1 req/run | 🟢 Safe |

---

## 6. Maintenance & Troubleshooting

### 1. Handling Empty Environment Variables
GitHub Actions secrets evaluate to empty strings `""` when undefined, which breaks simple fallback statements like `int(os.environ.get("SMTP_PORT", 587))`.
- **Fix**: Both scripts strip strings and validate numeric strings using `.strip().isdigit()`.

### 2. GasBuddy CSRF Token Extraction Failures
If GasBuddy changes their HTML entrypoint:
- Inspect `gas_tracker.py` line fetching `window.gbcsrf`.
- Verify user-agent header string matches modern desktop browsers.

### 3. Adding New Stations / Corridors
- **US**: Update `ZIP_CODES` list in `gas_tracker.py`.
- **Mumbai**: Add station entries to `MUMBAI_STATIONS` dictionary in `mumbai_gas_tracker.py` with attributes (`name`, `area`, `brand`, `petrol_prices`, `diesel_price`, `nitrogen`).

### 4. USD→INR: Yahoo 429s Are Expected

Not a defect. History falls back to Frankfurter, spot to open.er-api, and `actions/cache` carries `data/cache/` between runs. Symptom: the "what is driving the pair" card disappears from the email, because DXY/Brent/Nifty have no non-Yahoo source. Cosmetic — do not "fix" it by adding retries.

### 5. USD→INR: `.gitignore` Blanket `*.json`

The repo-wide `*.json` rule exists to protect `service_account.json`, but it also shadows `data/events.json` and `data/state.json`. Both are explicitly negated with `!data/...`. If you add another tracked JSON under `data/`, negate it too or it will vanish silently.

### 6. USD→INR: numpy matmul on macOS

Weighted sums in `fx_signals.py` are written as elementwise product plus reduction rather than `@` **on purpose**: the Accelerate BLAS backend raises spurious divide-by-zero and overflow flags on finite, well-scaled inputs, which buries real warnings. Do not simplify them back. Relatedly, the CRRA certainty equivalent normalises by a reference level before exponentiating — raising rates near 90 to the −11th power underflows otherwise. A CE is scale-equivariant, so this is exact, not an approximation.

### 7. USD→INR: Re-validating the Rules

`fx_backtest.run_backtest(..., rule="model")` vs `rule="percentile"` compares the two. Re-run after any change to `fx_signals.py`. If the percentile rule stops beating the baseline, change the email's framing to match rather than quietly ignoring the finding. `python -m unittest test_fx_signals` covers the model invariants, window rollover and deadline enforcement (21 tests).

## 3.6 Region switch (2026-12-04)
`gas_region.py` defines `REGIONS` (`ct_ny`, `nj`): ZIP list, ZIP metadata, the Costco rows the dashboard and email show, the Costco trend ZIPs and which commute modes may email. `gas_tracker`, `gas_dashboard` and `gas_cadence` read it once at import (`DEFAULT_REGION`, overridden by `GAS_REGION`). The fetch, the cloud run and the PC all share the repo default, so one line flips them together. In `ct_ny` the digest ranks Costco first and adds a 7-Eleven/Speedway line plus a pointer to their rewards apps; in `nj` the Norwalk-vs-NJ digest is unchanged apart from that same deals note.

## Supabase fuel schema (dual-write with the Google Sheet)

The US tracker's Sheet logs are also written to Postgres schema `fuel` in the Supabase project "tracker" (`fuel_db.py`):

| Table | Replaces tab | Natural key |
|---|---|---|
| `fuel.daily_cheapest` | Sheet1 (day's cheapest changes) | `(day, station, price)` |
| `fuel.price_log` | Price Log (one row per run, ET minute) | `checked_at` |
| `fuel.predictions` | Predictions (`price_predictor.FIELDS`) | `(made_on, target)` |

- Role `fuel_writer` has SELECT + INSERT only; RLS is forced with policies for that role alone; `anon`/`authenticated` have nothing. The connection string (Session pooler, user `fuel_writer.<project ref>`) lives only in the `SUPABASE_FUEL_DB_URL` secret.
- Every write is non-fatal and `ON CONFLICT DO NOTHING`; with the secret unset the whole module is a no-op.
- `fuel-sheet-import.yml` (manual) copies the existing Sheet tabs in; safe to re-run.
- **Cutover plan**: dual-write for about one week and compare row counts; then a follow-up PR drops `gspread` and the Sheet calls (`log_to_sheets`, `log_prediction`, `log_price_run`) and the `GCP_SERVICE_ACCOUNT` secret.
- Merge note: PR #19 also edits `gas_tracker.py`; these changes are four one-line additions, so a rebase should be trivial.
