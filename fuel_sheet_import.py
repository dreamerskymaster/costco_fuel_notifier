"""One-off, idempotent import of the Google Sheet "Fuel Trends" into Supabase schema ``fuel``.

Run by .github/workflows/fuel-sheet-import.yml (manual). Reads the three tabs READ-ONLY with the
same service account the tracker uses (service_account.json), inserts with ON CONFLICT DO NOTHING
and prints row counts per tab plus the final counts in the database. Needs SUPABASE_FUEL_DB_URL.
"""
from __future__ import annotations

import sys

import fuel_db
import gas_tracker
import price_predictor


def main() -> int:
    if not fuel_db.enabled():
        print("SUPABASE_FUEL_DB_URL is not set; nothing to do.")
        return 1
    import gspread
    book = gas_tracker._open_spreadsheet(gspread.service_account(filename=gas_tracker.SERVICE_ACCOUNT_FILE))

    daily = book.sheet1.get_all_values()
    log = book.worksheet(gas_tracker.PRICE_LOG_TAB).get_all_values()
    preds = book.worksheet("Predictions").get_all_values()
    pred_rows = [dict(zip(price_predictor.FIELDS, r)) for r in preds]

    for name, rows, importer in (("Sheet1", daily, fuel_db.import_daily),
                                 ("Price Log", log, fuel_db.import_price_log),
                                 ("Predictions", pred_rows, fuel_db.import_predictions)):
        new = importer(rows)
        print(f"{name}: {len(rows)} sheet row(s) read (incl. header), {new} new in Supabase.")
    print("Final counts in Supabase:", fuel_db.counts())
    return 0


if __name__ == "__main__":
    sys.exit(main())
