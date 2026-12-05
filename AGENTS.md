# AGENTS.md - Workspace Memory & User Preferences

## 1. User Vehicles & Profiles

### US Vehicle: Volkswagen Passat (2013 SE)
- **Engine / Fuel**: Regular Unleaded (87 Octane).
- **Fuel Tank Capacity**: **18.5 US Gallons** (70 Litres).
- **Highway Efficiency**: ~31 MPG (~573 miles highway cruising range).
- **Tyre Pressure Recommendation**: **34 PSI** (Cold Normal) / **38 PSI** (Loaded Highway).
- **Arbitrage Dynamic**: The Norwalk ↔ Jersey City round trip is ~120 miles. An 18.5-gal fill gives 570+ miles of range (4+ round trips). **Never buy gas in Connecticut**; fill up 100% in New Jersey at Costco Bayonne (`07002`) or Costco Teterboro (`07608`) to save ~$0.55–$0.60/gal (~$10.50+ per full tank).

### India Vehicle: Hyundai Venue (2019 Model)
- **Engine / Fuel**: Regular Petrol (91) / Diesel (BS-VI).
- **Fuel Tank Capacity**: 45 Litres (~₹4,680 full tank).
- **Tyre Pressure Recommendation**: **33 PSI** (Cold Normal) / **36 PSI** (Loaded Highway), Nitrogen preferred.

---

## 2. US Commute Corridor & Route Optimization (Non-Toll Preference)

- **Route**: Norwalk, CT (Home) ↔ 850 Westside Ave, Jersey City, NJ.
- **Timing**: Leaves Norwalk Friday after 5:00 PM EDT; returns from Jersey City Sunday evening.
- **E-ZPass & Toll Policy**: User holds a NY E-ZPass but **prefers to avoid tolls** and minimize travel costs:
  - **Friday (Norwalk → Jersey City) — 100% Toll-Free ($0.00)**:
    1. Take **Merritt Parkway (CT-15 S)** into **Hutchinson River Parkway (NY-15 S)** — completely bypasses the I-95 New Rochelle toll barrier.
    2. Cross Bronx Expressway (I-95 S) to the **George Washington Bridge (GWB)** — westbound into New Jersey is **100% Toll-Free**.
    3. Exit GWB onto **US-1&9 South (Tonnelle Ave)** straight to 850 Westside Ave — completely bypasses the NJ Turnpike toll.
    4. **Total Toll Paid**: **$0.00**.
  - **Sunday (Jersey City → Norwalk) — Toll-Minimized**:
    1. Take **US-1&9 North** through Jersey City up to GWB (Free, bypasses NJ Turnpike).
    2. Cross GWB Eastbound ($13.38 off-peak NY E-ZPass — *unavoidable Hudson River crossing*).
    3. Cross Bronx to **Hutchinson River Parkway North → Merritt Parkway (CT-15 N)** into Norwalk (Free, bypasses I-95 toll barrier).
- **Monitored ZIP Codes** (NJ corridor; since 2026-12-04 the default is the CT/NY set in `gas_region.py`, flip `DEFAULT_REGION` back to `nj` for NJ trips):
  - `06854` (Norwalk, CT - Home)
  - `06901` (Stamford, CT - I-95 corridor)
  - `10801` (New Rochelle, NY - Costco New Rochelle)
  - `07608` (Teterboro, NJ - Costco Teterboro on Route 46/I-80)
  - `07306` (Jersey City, NJ - 850 Westside Ave neighborhood)
  - `07002` (Bayonne, NJ - Costco Bayonne, ~4.5 mi south of Westside Ave)
  - *(Milford, CT `06460` is permanently removed).*

---

## 3. Credit Card Optimization Rules

### US Cards:
1. **Costco Gas**: Citi Costco Anywhere Visa (4% cash back, Visa only).
2. **Standalone Gas** (Mobil, Shell, CITGO, Lukoil, QuickChek, BP, Exxon, Speedway): Citi Costco Anywhere Visa (4% primary) or Amex Blue Cash Preferred (3% secondary).
3. **Supermarket Gas** (Stop & Shop, Walmart, BJ's): Excluded from 4%/3% bonus; earns base 1%.

### India Cards (Dad):
1. **HDFC Regalia**: 1% fuel surcharge waiver on ₹400–₹5,000 (max ₹500 waiver/cycle). **Best for Full Tanks (~₹4,600+)**.
2. **Amazon Pay ICICI**: 1% fuel surcharge waiver on ₹400–₹4,000 (uncapped). **Best for top-ups ≤ ₹4,000**.
3. **HSBC RuPay (Cashback) & Mastercard Debit**: Excluded (no fuel waiver; 0% reward points on fuel across all Indian cards).

---

## 4. Workflows & Schedules

- **US Tracker (`gas_tracker.py`)**:
  - Runs on each push of `data/gas_snapshot.json` from the Mac (`mac/gas_fetch.sh`, launchd `com.local.gasfetch`, ~every 3 h while the Mac is awake and online). GasBuddy turns away GitHub's runners since 2026-10-26.
  - Daily watchdog `0 14 * * *`: fails (GitHub emails) if the Mac hasn't pushed for 24 h.
  - Friday/Sunday alerts go out on the first Mac push inside the window (Fri 12–7 PM ET, Sun 12–8 PM ET); no push in the window, no alert.
- **Mumbai Daily Digest (`mumbai_gas_tracker.py`)**: `30 1 * * *` (7:00 AM IST)
- **Road Trip Digest (`road_trip_tracker.py`)**: `0 0 * * *` (5:30 AM IST on trip dates; last trip 2026-10-17, then retire the workflow)
- **USD→INR Remittance Brief (`usd_inr_tracker.py`)**: `11 12 * * *` daily digest; `37 */3 * * *` threshold alerts (silent unless triggered)
- **INR→USD Credila Brief (`inr_usd_tracker.py`)**: `23 13 * * *` daily check; emails only on window open, 2 days before close, or the weekly day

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
