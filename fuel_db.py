"""Supabase (Postgres) store for the US fuel logs: schema ``fuel`` in project "tracker".

Dual-write companion to the Google Sheet "Fuel Trends" (see CLAUDE.md, "Supabase fuel schema").
Every public ``log_*`` function is NON-FATAL, like the Sheet logging it sits beside: it catches
errors, prints one short line and returns False/0. All of them are a complete no-op when
``SUPABASE_FUEL_DB_URL`` (the Session-pooler connection string for role ``fuel_writer``)
is not set. The URL is only ever read from the environment, never printed.

Inserts are ``ON CONFLICT DO NOTHING`` on each table's natural key, so re-running the
Sheet import (``fuel_sheet_import.py``) or a retried CI run never duplicates a row.
"""
from __future__ import annotations

import os
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ENV_VAR = "SUPABASE_FUEL_DB_URL"

DAILY_SQL = ("INSERT INTO fuel.daily_cheapest (day, station, zip, price) VALUES (%s, %s, %s, %s) "
             "ON CONFLICT (day, station, price) DO NOTHING")
PRICE_LOG_COLS = ["checked_at", "day", "mode", "cheapest_station", "cheapest_zip", "cheapest_listed",
                  "cheapest_net", "nj_station", "nj_listed", "nj_net", "ct_station", "ct_listed", "ct_net",
                  "costco_bayonne", "costco_teterboro", "nj_saving_vs_ct", "emailed"]
PRICE_LOG_SQL = (f"INSERT INTO fuel.price_log ({', '.join(PRICE_LOG_COLS)}) "
                 f"VALUES ({', '.join(['%s'] * len(PRICE_LOG_COLS))}) ON CONFLICT (checked_at) DO NOTHING")
# Same 14 columns, same order, as price_predictor.FIELDS
PREDICTION_COLS = ["made_on", "target", "today_price", "predicted", "low", "high", "confidence",
                   "bias_c", "dir_pred", "actual", "error_c", "in_range", "dir_actual", "note"]
PREDICTION_SQL = (f"INSERT INTO fuel.predictions ({', '.join(PREDICTION_COLS)}) "
                  f"VALUES ({', '.join(['%s'] * len(PREDICTION_COLS))}) ON CONFLICT (made_on, target) DO NOTHING")


def enabled() -> bool:
    return bool(os.environ.get(ENV_VAR))


# ---- row mapping (pure; also used by the Sheet import) -------------------------------------------

def _num(v):
    """'', None -> None; '$4.09' / '3.459' / 3.459 -> Decimal."""
    if v is None:
        return None
    s = str(v).strip().replace("$", "").replace(",", "")
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _text(v):
    s = "" if v is None else str(v).strip()
    return s or None


def _day(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def daily_row(day, station, zip_code, price):
    """(day, station, zip, price) for fuel.daily_cheapest, or None if it is not a data row."""
    d, p, name = _day(day), _num(price), _text(station)
    if d is None or p is None or name is None:
        return None
    return (d, name, str(zip_code or "").strip(), p)


def price_log_row(row):
    """Map one Price Log row (the 17 cells log_price_run builds / the Sheet tab holds, in
    PRICE_LOG_HEADER order, 'YYYY-MM-DD HH:MM' Eastern time) to a fuel.price_log tuple, or None."""
    row = list(row) + [""] * (17 - len(row))
    try:
        checked = datetime.strptime(str(row[0]).strip(), "%Y-%m-%d %H:%M").replace(tzinfo=ET)
    except ValueError:
        return None                                    # header row or junk
    numeric = {5, 6, 8, 9, 11, 12, 13, 14, 15}
    vals = [_num(row[i]) if i in numeric else _text(row[i]) for i in range(1, 17)]
    return (checked, *vals)


def prediction_row(row: dict):
    """Map a price_predictor row (dict keyed by FIELDS; values may be CSV strings) or None."""
    made, target = _day(row.get("made_on")), _day(row.get("target"))
    if made is None or target is None:
        return None
    in_range = str(row.get("in_range", "")).strip().lower()
    return (made, target,
            *[_num(row.get(k)) for k in ("today_price", "predicted", "low", "high", "confidence", "bias_c")],
            _text(row.get("dir_pred")),
            _num(row.get("actual")), _num(row.get("error_c")),
            {"true": True, "false": False}.get(in_range),
            _text(row.get("dir_actual")), _text(row.get("note")))


# ---- database ------------------------------------------------------------------------------------

def _connect():
    import psycopg                                      # imported lazily: unused when disabled
    # prepare_threshold=None keeps this safe behind a transaction-mode pooler too
    return psycopg.connect(os.environ[ENV_VAR], connect_timeout=10, prepare_threshold=None)


def _insert(sql: str, rows: list, label: str, strict: bool = False) -> int:
    """Insert rows; return how many were new. Non-fatal unless strict (the import uses strict)."""
    rows = [r for r in rows if r is not None]
    if not enabled() or not rows:
        return 0
    try:
        with _connect() as conn, conn.cursor() as cur:
            new = 0
            for r in rows:
                cur.execute(sql, r)
                new += max(cur.rowcount, 0)
        print(f"Supabase fuel.{label}: {new} new of {len(rows)} row(s).")
        return new
    except Exception as e:                              # never print the URL: only the error class + message
        if strict:
            raise
        print(f"Could not write to Supabase fuel.{label}: {type(e).__name__}: {str(e)[:200]}")
        return 0


def log_daily_cheapest(day, station, zip_code, price, strict: bool = False) -> int:
    return _insert(DAILY_SQL, [daily_row(day, station, zip_code, price)], "daily_cheapest", strict)


def log_price_run(row, strict: bool = False) -> int:
    return _insert(PRICE_LOG_SQL, [price_log_row(row)], "price_log", strict)


def log_prediction(row: dict, strict: bool = False) -> int:
    return _insert(PREDICTION_SQL, [prediction_row(row)], "predictions", strict)


def import_daily(rows: list, strict: bool = True) -> int:
    return _insert(DAILY_SQL, [daily_row(*r[:4]) for r in rows if len(r) >= 4], "daily_cheapest", strict)


def import_price_log(rows: list, strict: bool = True) -> int:
    return _insert(PRICE_LOG_SQL, [price_log_row(r) for r in rows], "price_log", strict)


def import_predictions(rows: list, strict: bool = True) -> int:
    return _insert(PREDICTION_SQL, [prediction_row(r) for r in rows], "predictions", strict)


def counts() -> dict:
    """Row counts per table (for the import's summary)."""
    out = {}
    with _connect() as conn, conn.cursor() as cur:
        for t in ("daily_cheapest", "price_log", "predictions"):
            cur.execute(f"SELECT count(*) FROM fuel.{t}")
            out[t] = cur.fetchone()[0]
    return out
