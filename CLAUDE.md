# CLAUDE.md - Project Context & Token-Efficient Developer Guide

## Project Overview
**Costco & Fuel Notifier** is an automated multi-pipeline monitoring suite built with Python and GitHub Actions. It monitors live regular gas/petrol/diesel prices along US and India commute routes, picks the best credit card per fill (US: Citi Costco Visa 4% / Amex Blue Cash Preferred 3% on gas; Mumbai: Dad's HDFC Regalia / Amazon Pay ICICI surcharge waivers), logs US trends to Google Sheets, tracks USD→INR and INR→USD transfer costs, and dispatches responsive daily HTML email digests.

**Runs on GitHub Actions, except the US gas fetch.** GasBuddy turns away GitHub's runners (since 2026-10-26), so a Mac launchd job fetches those prices and pushes them (see pipeline 1). The only local checkout is the launchd clone `~/Projects/costco_fuel_notifier`; don't edit there, work in a fresh clone or worktree. Vehicles, routes, card rules and schedules live in `AGENTS.md` (`MEMORY.md` points there).

## Status (2026-12-04) — CT/NY focus, NJ is a switch (branch `feat/ct-ny-focus`, draft PR)
- Ajith: no NJ trips for ~2 months, so the digest watches Costco gas near Norwalk/Milford CT and nearby NY, plus 7-Eleven and Speedway. `gas_region.py` holds both areas; `DEFAULT_REGION = "ct_ny"`. **Back to NJ in February: change `DEFAULT_REGION` to `"nj"`** (env `GAS_REGION=nj` overrides locally). The PC fetch (`gas_fetch.ps1`) imports `ZIP_CODES` from the repo with no env var, so it follows after its next `git pull`; keep `GAS_REGION` unset on the PC.
- CT/NY ZIPs: Norwalk 06854, Milford 06460, Stamford 06901, Bridgeport 06610, Brookfield 06804, Waterbury 06705, Port Chester 10573, Yonkers 10701, New Rochelle 10801, Nanuet 10954. Costco gas sites (OSM brand Costco, ZIP by nearest centroid): Milford, Brookfield, Waterbury, New Rochelle, Nanuet. GasBuddy decides what a ZIP search returns; a Costco shows only once priced (New Rochelle never has so far).
- Email (CT/NY): best Costco fill, one line of all five Costco prices, cheapest 7-Eleven/Speedway, the line "Check the 7-Eleven (7Rewards) / Speedy Rewards app for your personal deals." (the repo can't see his personal deals; no phone numbers in code). Cadence: one Friday fill-up check (`FRIDAY_FILLUP`) plus the weekday Norwalk 90-day-low alert; no Sunday alert. Stations outside the region (an old snapshot) are ignored until the PC's next fetch.
- Price Log Sheet columns for NJ/Bayonne/Teterboro stay (blank in CT/NY mode). Dashboard trend key `nj_costco` now holds the region's Costcos, labelled by `trend.costco_label`.

## Status (2026-12-03) — honest models, short emails (branch `feat/concise-emails-ml`)
- US gas digest and USD→INR brief cut to ~12 lines each (headline/decision, top 5, one model-record footer); subjects unchanged. Removed explanations moved to `ARCHITECTURE.md` §3.5. Previews: `docs/previews/{before,after}_*` via `scripts/preview_emails.py` (sends nothing).
- Model review (`docs/model-report-2026-12.md`, `scripts/measure_models.py`): walk-forward now trains only on resolved labels (`walk_forward(..., horizon=H)`); every direction needs `ml_core.has_direction_edge` (≥5 pp over the majority, ≥50 non-overlapping windows), so USD/INR shows no direction; FX 80% range = spot-centred, vol-scaled adaptive conformal (~79%); gas daily = tomorrow = today, conformal band (79%).
- Credila/Mumbai/road-trip layouts untouched; the Credila ML card shares `fx_outlook`, so its range/record numbers changed with the fixes.

## Status (2026-10-29) — US gas moved to Mac fetch + cloud pipeline
- **Why**: from 2026-10-26 22:06 UTC every gas run got "No stations found". Cloudflare challenges GasBuddy `/home` from cloud IPs (a Cloudflare Worker got 403 `cf-mitigated: challenge`); a residential Mac still gets 200. GasBuddy's ToS bans automated access outright, with no personal-use carve-out. Don't add proxies, VPNs, browser impersonation or relays to get past the block. No free, licensed station-level feed exists: TomTom/HERE/INRIX are sales-only; Google Places fuelOptions needs a card, caps free use near 2 runs/day, forbids storing prices and mostly lacks Costco; EIA is weekly regional only.
- **Now**: the Mac runs `gas_tracker.py --fetch-only` and pushes `data/gas_snapshot.json`. The push runs `schedule.yml`, which reads the snapshot (`GAS_SNAPSHOT`, refuses anything over 6 h old) and does everything else as before, plus `data/gas_dashboard.json` for the phone page https://gas.skconsulting.workers.dev/ (static `site/`, Cloudflare Workers assets, reads the JSON live from GitHub raw; `?ref=<branch>` previews a branch).
- **Source test 2026-11-06 → 11-20** (`gcp/gas_compare/`, README there): Cloud Run job `gas-compare` in GCP project `ajith-automations` compares Google Places fuel prices with the Mac's GasBuddy snapshot at 7:30 AM and 5:30 PM ET and emails Ajith one scorecard a day, then a final verdict on 11-20. It sends no gas alerts and touches nothing in this pipeline. Places runs under a 32/day quota cap (≤992/month, inside the 1,000 free) with the job's service account (no API key). First probe: Google had 158 priced stations (incl. Stamford) vs GasBuddy's 60, cheapest prices within ~1¢, but median price age 13 h and no price for Costco Teterboro or New Rochelle. Decide after 11-20 whether to swap the fetch.
- Older status (2026-10-15, closed out) follows.
- All workflows green. 69 offline tests passed then; 77 now with `test_gas_snapshot`.
- PRs #1–#9 merged; no open PRs. #9 combined #6 (forex-card routes + live Global Pay quote), #7 (FX BCC + `FX_ADDITIONAL_RECEIVERS`) and #8 (docs).
- No local checkout anywhere: the old OneDrive copy was deleted 2026-10-15. Work from a fresh clone. The GCP service-account key now exists only as the `GCP_SERVICE_ACCOUNT` secret; if it's ever needed again, mint a new key for the Sheets service account in the GCP console and paste it into the secret.

## Next (only if reopened)
- After the last road trip (2026-10-17), disable or delete `.github/workflows/road_trip_schedule.yml`.
- Confirm Dad's HSBC card variant: RuPay **Cashback** = no fuel waiver (current assumption); RuPay **Platinum** = 1% on ₹400–₹4,000, ₹250/month cap → edit its `DAD_CARDS` entry. If his Regalia is now Regalia Gold, recheck the waiver range.
- INR→USD: once the student makes a real transfer, store it as `GLOBALPAY_RECEIPT` / `WIRE_RECEIPT` to check the live quotes against what was charged.
- USD→INR: refresh `data/events.json` with 2027 RBI MPC and FOMC dates; the current list ends Dec 2026.
- USD→INR: `data/history.csv` appends a second row when the digest and an alert both fire on one day (18 dates as of 2026-11-04). Dedupe by date (keep the last) before analysing, or make `append_history` upsert by date.

## Pipelines & Data Flow

### 1. US Fuel Notifier (`gas_tracker.py`)
- **Coverage** (`GAS_REGION=nj`; default is now `ct_ny`, see the 2026-12-04 status): Norwalk, CT (`06854`) → Stamford, CT (`06901`) → New Rochelle, NY (`10801`) → Teterboro, NJ (`07608`) → Jersey City, NJ (`07306` / 850 Westside Ave) → Bayonne, NJ (`07002` / Costco). *Milford, CT (`06460`) removed.*
- **Vehicle Profile**: **Volkswagen Passat (2013 SE)** — 18.5 gal (70 L) tank, 31 mpg hwy, 570+ mile range, recommended cold tyre pressure 34 PSI (normal) / 38 PSI (loaded highway).
- **Route Optimization (Non-Toll / E-ZPass Minimization)**:
  - **Friday (Norwalk → 850 Westside Ave, Jersey City)**: **100% Toll-Free ($0.00)** via Merritt Pkwy (CT-15 S) → Hutchinson River Pkwy (NY-15 S) → Cross Bronx/I-95 → GWB (Free westbound) → US-1&9 South/Tonnelle Ave directly to Westside Ave (bypassing I-95 New Rochelle toll barrier & NJ Turnpike).
  - **Sunday (Jersey City → Norwalk)**: **Toll-Minimized** via US-1&9 North (Free) → GWB Eastbound ($13.38 off-peak NY E-ZPass) → Hutchinson River Pkwy North → Merritt Pkwy North (Free). Avoids NJ Turnpike and I-95 tolls.
- **Arbitrage Strategy**: Leveraging Passat's 18.5-gal capacity and 570-mile range (~120 mi round trip), user can complete multiple trips on a single fill-up, completely avoiding high CT fuel taxes. Fills 100% at Costco Bayonne or Teterboro (saving ~$10+ per fill).
- **Card Optimization**:
  - **Costco Gas**: Citi Costco Anywhere Visa (4% cash back, Visa only).
  - **Standalone Gas**: Citi Costco Visa (4%) / Amex Blue Cash Preferred (3%).
  - **Supermarket Gas (Stop & Shop)**: Excluded by MCC rules (1% base).
- **Workflow**: `.github/workflows/schedule.yml` runs on each Mac push of `data/gas_snapshot.json` (paths filter, main only). The old 3-hourly and Fri/Sun crons are gone: weekend alerts go out on the first Mac push inside the window, so an asleep Mac means no alert. A daily `0 14 * * *` watchdog job only runs `gas_snapshot.py check --max-age-h 24` and fails if the Mac has gone quiet. Manual runs use the current snapshot and email only with the `force_email` input.
- **Mac fetcher**: `mac/gas_fetch.sh`, installed by `zsh mac/install.sh` from `~/Projects/costco_fuel_notifier` on main (launchd `com.local.gasfetch`, every 30 min; it fetches only when the snapshot is ≥170 min old and waits 60 min after a failed fetch). Log: `~/Library/Logs/costco-fuel-notifier/gas-fetch.log`. Uninstall: `launchctl bootout gui/$(id -u)/com.local.gasfetch`.
- **Dashboard**: every run writes `data/gas_dashboard.json` (Costco card for 07608/07002/10801, 90-day Norwalk vs NJ Costco trend, best fill, areas) and `data/gas_email.html` (the digest exactly as emailed, every address scrubbed by `gas_dashboard.scrub`, since the repo is public). `site/index.html` shows the freshness bar, Costco card, the email (shadow DOM; on phones the `gb-*` classes turn the 540px table into one card per pump) and the trend. Redeploy only when `site/` changes: `npx wrangler deploy` (config `wrangler.jsonc`, Cloudflare account skconsulting).
- **Old prices are hidden everywhere** (Ajith, 2026-10-30): stations whose price was posted more than 12 h before the fetch are dropped at the start of `main()`, so they reach no email, dashboard, Sheet or history. If every price is old (overnight), the run exits 0 and logs nothing. New Rochelle `10801` has never returned a Costco (24 days of history). Stamford `06901` has never returned stations, which predates this change.
- **Email cadence (`gas_cadence.py`, state in committed `data/gas_state.json`)**: prices are checked and appended to the Google Sheet's **Price Log** tab every run; emails go out only for (a) one Friday departure + one Sunday return alert per weekend (NJ travel is weekend-only), or (b) Mon–Fri, a new 90-day low in the cheapest Norwalk (06854) listed price (needs 7 logged days). Nothing else. **Landmine**: the old gate stored its memory in git-ignored `data/thread_state.json`, so every CI run started blank and emailed (the Monday emails, Oct 2026). Any gate state must live in a committed file.
- **Self-graded daily prediction (`price_predictor.py`, `data/predictions.csv`, Sheet tab "Predictions")**: first run each day grades yesterday's forecast of the cheapest Norwalk price (error ¢, in 80% range, direction, "what went wrong"), then predicts **tomorrow = today** with direction "flat", a split-conformal range at nominal 90% on the last 30 residuals (min 2¢; 10¢ prior until 10 graded days; covered 79% of 48 graded days to 2026-12-01, the old ±90th-percentile band 62.5% live), and confidence = share of recent days that moved <2¢. The email shows only "Tomorrow (Norwalk): ~$x (80% range)"; the grade stays in the CSV/Sheet. **Why (2026-10-30 backtest, 21 graded days)**: the price moves in steps (flat 62% of days, else 6–10¢ jumps), and the old today + EIA/7 + bias model lost to persistence (miss 3.60¢ vs 3.05¢, direction 33% vs 52%, range coverage 57% vs ~75%). Any share of the EIA trend made it worse. Re-test once months of history exist.



### 2. Mumbai Fuel Notifier (`mumbai_gas_tracker.py`)
- **Coverage**: Versova → Andheri West → JVLR → Powai → Airoli → Ghansoli (Navi Mumbai).
- **Sorting**: Petrol Section (lowest to highest) followed by Diesel Section (lowest to highest).
- **Visuals**: Diesel prices highlighted in **Purple (`#6b21a8`)**; Nitrogen tyre inflation availability (`🎈 Nitrogen` vs `💨 Air Only`).
- **Vehicle Profile**: Hyundai Venue (2019) cold tyre recommendation (33 PSI normal / 36 PSI highway) and full tank (45L) cost estimates.
- **Card Optimization**: Dad's card rules via `recommend_card(amount)`:
  - **HDFC Regalia**: 1% fuel surcharge waiver on ₹400 – ₹5,000 (max ₹500/cycle); recommended for full tanks (~₹4,600+).
  - **Amazon Pay ICICI**: 1% fuel surcharge waiver on ₹400 – ₹4,000 (uncapped); recommended for top-ups ≤ ₹4,000.
  - **HSBC RuPay & Mastercard Debit**: Excluded (no fuel waiver; 0% reward points on fuel across all cards).
- **Workflow**: `.github/workflows/mumbai_schedule.yml` (Cron: `30 1 * * *` = 7:00 AM IST; auto-skips on road trip dates).

### 3. One-Time Road Trip Fuel & Route Digest (`road_trip_tracker.py`)
- **Coverage**: Mumbai ↔ Goa (choice of NH48 via Kolhapur vs NH66 Coastal) & Mumbai ↔ Pune (Mumbai-Pune Expressway).
- **Dates (IST)**: Sep 30, Oct 4, Oct 9, Oct 10, Oct 15, Oct 17 (2026). Retire the workflow after Oct 17.
- **Navigation**: Visual route comparison cards with 1-tap Google Maps Driving Directions and Waze links.
- **Card & Vehicle**: Dad's credit card swipe recommendations & Venue 36 PSI highway tyre advisory.
- **Workflow**: `.github/workflows/road_trip_schedule.yml` (Cron: `0 0 * * *` = 5:30 AM IST).


### 4. USD→INR Remittance Notifier (`usd_inr_tracker.py`)
- **Purpose**: ~$3,000/month USD→India transfers, sent around the 15th with ~14 days of flexibility.
- **Core finding (do not undo)**: timing the rate is near worthless at this size; provider choice is worth ~8× more and is certain. Walk-forward over 45 monthly windows (5y ECB data): percentile ≥85 rule **+₹142/mo**, optimal-stopping model **−₹49/mo**, perfect hindsight **+₹1,163/mo**, best-vs-worst provider spread **₹9–10k per transfer**. The email therefore leads with the provider decision and prints the timing rule's track record beside its verdict.
- **Model**: `log S = a + b·t + x`, `x` an AR(1) residual; optimal stopping by backward induction under CRRA risk aversion. Computed and displayed as context, but does **not** drive the verdict — its drift term always argues for waiting in a depreciating currency.
- **Data**: Frankfurter/ECB (history, primary), Yahoo Finance (intraday spot + DXY/Brent/Nifty), open.er-api.com (spot fallback), Wise public comparison API (provider rates, incl. competitors).
- **Modes**: `--mode digest` | `--mode alert` (silent unless triggered) | `--mode dry-run` (writes `preview.html`).
- **Workflows**: `.github/workflows/usd_inr_schedule.yml` (`11 12 * * *`), `usd_inr_alert.yml` (`37 */3 * * *`).
- **Live config (2026-09-26)**: repo variable `CURRENT_PROVIDER=Remitly` (Ajith mostly uses Remitly, so the email prices switching *from* it). Recipients = `RECEIVER_EMAIL` + `FX_EXTRA_RECEIVERS` (a second person, PR #2) + `FX_ADDITIONAL_RECEIVERS`, all BCC. Other tunables unset → defaults ($3,000, payday 15, 14 days flex, 85th percentile, γ=3).
- **Observed 2026-09-22 → 11-04 (44 logged days)**: Remitly was best of 9 on 30/39 days after it was set; median gap to the best ₹0, max ₹622; Remitly markup median 0.15%, no promo decay (negative readings are the once-daily mid-market reference lagging, not real). Spot 95.87 → 94.83 (low 94.59, high 96.96). The whole October window was HOLD then FORCED_SEND because the rupee strengthened, so the rule didn't invent urgency. Leader rotates (Remitly/WorldRemit/Xoom/SBI); the laggards are stable (Wise ~₹1,000 behind on its $19.62 fee, US banks 3.3–3.9% all-in).
- **Landmines**: forecasts must anchor on today's close (invariant: horizon 0 == spot, reservation at `days_left=0` == spot); don't replace the elementwise weighted sums in `fx_signals.py` with `@` (macOS Accelerate BLAS raises spurious FP warnings); Yahoo 429s are normal and expected; `.gitignore`'s blanket `*.json` is negated for `data/events.json` and `data/state.json`.

### 5. INR→USD Credila Brief (`inr_usd_tracker.py`)
- **Purpose**: a student in the US moves ~$1,000/month from a **Credila** education loan to her **Chase** account, choosing between a **Credila wire** (funds sit in the HSBC India account opened at loan signing and leave by SWIFT at HSBC's TT-selling card rate) and **Credila Global Pay** (WSFx GlobalPay, priced from WSFx's live calculator), plus two forex cards she holds (see below).
- **Core finding (do not undo)**: timing loses in this direction too — waiting for a cheap dollar within a 14-day window cost **₹108/mo** vs sending on day one over 55 windows (hindsight ceiling ₹312/mo), because the rupee drifts weaker. The brief says "send on day one" and leads with route choice: the Global Pay **break-even rate** vs a wire with charges set to **OUR**.
- **Data**: HSBC India + IOB card-rate HTML pages (parsed by cell offset; a layout change returns None and falls back to `WIRE_MARKUP_PCT`), Frankfurter/Yahoo mid, Wise `v3/quotes` as a yardstick (not usable by a US-resident sender).
- **Facts baked in** (checked Sept 2026): Chase $15 incoming international wire (College Checking too); HSBC OUR ₹1,200 + GST, app remittance otherwise free; GST on conversion per CGST Rule 32(2)(b); loan-funded education remittance = 0% TCS. Convera GlobalPay for Students pays institutions only — not a route to a personal Chase account.
- **Forex cards (added Oct 2026)**: she also holds a **WSFx Global Pay card** and a **Thomas Cook Borderless card**. Neither can transfer to a bank, so the card routes model load → US ATM cash (card $2 + ~$3.22 ATM-owner surcharge each, `CARD_ATM_WITHDRAWALS`=2) → free Chase cash deposit. On 2026-10-11 Thomas Cook (₹97.04, +0.3%) was cheapest overall at ₹98,230 for $1,000; the Global Pay *remittance* on its live quote (₹98.29 + ₹1,499) was the dearest non-SHA route, so the old 1% guess was far too generous.
- **Live quote sources (no key)**: WSFx `apimerged.wsfx.in/b2cCalculator` (REMITTANCE/HOTTISSUER, FOREXCARD/WSFXGLOBALSCC) — answers without the site's auth token, so **never commit that token** (public repo). Thomas Cook `services.thomascook.in/tcRevampForexRS/generic/rateCards/2` needs the `requestId` and `c2Vzc2lvbklk` cookies from a GET of the rate-card page, echoed as `requestId`/`sessionId` headers; its static HTML rate (2024) is stale. All fall back to the `*_MARKUP_PCT` variables.
- **Gate landmine**: the 0.1% rate-change gate may skip only the weekly brief. It once applied to every scheduled email, so a flat rate could silence the window-open (15th) and last-call (27th) reminders.
- **Modes**: `--mode digest` (emails only on window open, 2 days before close, weekly day) | `force` | `dry-run` (writes `inr_usd_preview.html`).
- **Workflow**: `.github/workflows/inr_usd_schedule.yml` (`23 13 * * *`), shares the `usd-inr-notifier` concurrency group. State in `data/inr_usd_state.json` (negated in `.gitignore`), history in `data/inr_usd_history.csv`.

### 6. ML outlooks (shared by all emails)
- **`ml_core.py`**: numpy-only L2 logistic/ridge + expanding-window walk-forward. Every probability in an email is printed with its own out-of-sample record; a model without an edge (`WalkForward.has_edge`) is labelled Low confidence and, for FX, replaced by the base rate.
- **US gas (`us_fuel_forecast.py`)**: P(PADD 1B weekly retail rises next week) + expected ¢ move, from retail Δ1–2w, NY Harbor wholesale Δ1/2/4w and margin vs 52w mean (EIA weekly, free, back to 1993). Walk-forward 2008–2026: **77% right vs 56% base rate** (977 weeks). Logs per-station prices to `data/us_station_history.csv` (rolling year) so "is today low?" switches to your own stations after 7 logged days.
- **USD/INR (`fx_outlook.py`)**: direction at 2 weeks / 1 month. **Finding (do not oversell)**: trained only on resolved windows, the model is right 59% vs 64% (2w, 64 windows) and 59% vs 69% (1m, 29), so no direction is shown (gate: `ml_core.has_direction_edge`). The 80% range is spot-centred, scaled by 20-day vol and calibrated by adaptive conformal inference: 79% (2w) / 78% (1m) walk-forward. One line in the USD→INR brief; a card in the Credila brief.
- **India fuel (`india_fuel.py`)**: `priceapi.indiatoday.in` is dead (emails showed ₹104.21 petrol vs ₹111.21 real). Prices now from goodreturns.in (today + 10 days + monthly first/last; Mumbai/Pune/Thane) then bankbazaar.com (today only; Goa). Plausibility bands and diesel>petrol rejection guard against scrape glitches (bankbazaar once showed Goa diesel ₹113.51). Outlook is **rule-based, not ML** (prices are administered; one revision in 6 months): days stable, revision base rate, Brent-in-rupees vs the month of the last revision. History in `data/india_fuel_history.csv`. Navi Mumbai stations use Thane's price.
- `schedule.yml` and `mumbai_schedule.yml` now commit their history CSVs (`contents: write`, pull-rebase retry).

## Environment Variables & Secrets

| Secret Name | Required By | Description | Default / Example |
| :--- | :--- | :--- | :--- |
| `SENDER_EMAIL` | All pipelines | Gmail address sending digests | `yourname@gmail.com` |
| `SENDER_PASSWORD` | All pipelines | 16-character Gmail App Password | `abcd efgh ijkl mnop` |
| `RECEIVER_EMAIL` | US Tracker | Recipient for US fuel digest | `you@example.com` |
| `MUMBAI_RECEIVER_EMAIL` | Mumbai | Recipient(s) for Mumbai digest (comma-separated supported) | `family@example.com` |
| `FX_RECEIVER_EMAIL` | USD→INR | Recipient(s) for remittance brief; falls back to `RECEIVER_EMAIL` | `you@example.com` |
| `FX_EXTRA_RECEIVERS` | Optional | Extra recipient(s) appended & de-duplicated. Separate secret because **the repo is public** — never put an address in a workflow file | `friend@example.com` |
| `FX_ADDITIONAL_RECEIVERS` | Optional | More USD→INR recipient(s), comma-separated. A third secret so new people can be added without overwriting the others (secret values can't be read back). **All FX recipients are BCC**: the visible To is the sender | `colleague@example.edu` |
| `INR_USD_RECEIVER_EMAIL` | INR→USD | Recipient(s) for the Credila→Chase brief. No fallback to `RECEIVER_EMAIL` by design | `student@example.com` |
| `GCP_SERVICE_ACCOUNT` | US Tracker | Raw JSON content of GCP Service Account | `{"type": "service_account"...}` |
| `SMTP_SERVER` | Optional | SMTP host | `smtp.gmail.com` |
| `SMTP_PORT` | Optional | SMTP port | `587` |

## Quick Commands
```bash
# Environment Setup
python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt

# Run US Tracker locally
SENDER_EMAIL="me@gmail.com" SENDER_PASSWORD="pass" RECEIVER_EMAIL="me@gmail.com" python gas_tracker.py

# Run Mumbai Tracker locally
SENDER_EMAIL="me@gmail.com" SENDER_PASSWORD="pass" MUMBAI_RECEIVER_EMAIL="dad@gmail.com" python mumbai_gas_tracker.py

# Run USD→INR remittance brief locally
python usd_inr_tracker.py --mode dry-run        # render preview.html + preview.txt, send nothing
python scripts/preview_emails.py                # gas digest + USD→INR brief -> docs/previews/after_* (no send, no writes)
python scripts/measure_models.py                # walk-forward record behind docs/model-report-2026-12.md
SENDER_EMAIL="me@gmail.com" SENDER_PASSWORD="pass" FX_RECEIVER_EMAIL="me@gmail.com" python usd_inr_tracker.py --mode digest
python -m unittest test_fx_signals              # 28 offline tests

# Run INR→USD Credila brief locally
python inr_usd_tracker.py --mode dry-run        # render inr_usd_preview.html
python -m unittest test_fx_outbound             # 18 offline tests
python -m unittest test_fx_bcc                  # 1 offline test (BCC-only delivery)

# ML outlooks
python us_fuel_forecast.py                      # print this week's fill-up outlook + reliability table
python -m unittest test_ml_outlooks             # 12 offline tests
python -m unittest test_gas_cadence             # 10 offline tests
python -m unittest test_gas_snapshot            # 8 offline tests (Mac hand-off, dashboard data, address scrub, old-price filter)

# US gas, Mac side
python gas_tracker.py --fetch-only              # live GasBuddy fetch -> data/gas_snapshot.json (no secrets)
GAS_SNAPSHOT=data/gas_snapshot.json python gas_tracker.py   # cloud path, from the snapshot
```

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
