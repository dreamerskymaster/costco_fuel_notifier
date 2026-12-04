"""fuel_db: no-op without env, non-fatal on error, row mapping. Fakes only, never a real database."""
from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from decimal import Decimal
from unittest import mock

import fuel_db
import price_predictor

URL = "fake-connection-string-for-tests"
LOG_ROW = ["2026-12-03 14:05", "Thu", "NORMAL", "Costco", "07002", 3.899, 3.8, "Shell", 4.0, 3.95,
           "Mobil", 4.2, 4.1, 3.899, "", 0.15, "no"]
PRED = dict(made_on="2026-12-02", target="2026-12-03", today_price="4.490", predicted="4.493", low="4.463",
            high="4.523", confidence="0.60", bias_c="0.00", dir_pred="flat", actual="4.430", error_c="-6.30",
            in_range="False", dir_actual="down", note="Missed low")


class FakeCursor:
    def __init__(self, log, rowcount=1):
        self.log, self.rowcount = log, rowcount

    def execute(self, sql, params=()):
        self.log.append((sql, params))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self, log, rowcount=1):
        self.log, self.rowcount = log, rowcount

    def cursor(self):
        return FakeCursor(self.log, self.rowcount)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FuelDbTests(unittest.TestCase):
    def env(self, **kw):
        return mock.patch.dict(os.environ, kw, clear=False)

    def test_noop_without_env(self):
        os.environ.pop(fuel_db.ENV_VAR, None)
        with mock.patch.object(fuel_db, "_connect") as conn:
            self.assertEqual(fuel_db.log_daily_cheapest(date(2026, 12, 3), "Costco", "07002", 3.899), 0)
            self.assertEqual(fuel_db.log_price_run(LOG_ROW), 0)
            self.assertEqual(fuel_db.log_prediction(PRED), 0)
        conn.assert_not_called()
        self.assertFalse(fuel_db.enabled())

    def test_writes_use_on_conflict_do_nothing(self):
        log = []
        with self.env(**{fuel_db.ENV_VAR: URL}), mock.patch.object(fuel_db, "_connect", lambda: FakeConn(log)):
            self.assertEqual(fuel_db.log_daily_cheapest(date(2026, 12, 3), "Costco", "07002", 3.899), 1)
            self.assertEqual(fuel_db.log_price_run(LOG_ROW), 1)
            self.assertEqual(fuel_db.log_prediction(PRED), 1)
        self.assertEqual(len(log), 3)
        for sql, _ in log:
            self.assertIn("ON CONFLICT", sql)
            self.assertIn("DO NOTHING", sql)

    def test_duplicate_counts_zero(self):
        with self.env(**{fuel_db.ENV_VAR: URL}), mock.patch.object(fuel_db, "_connect", lambda: FakeConn([], 0)):
            self.assertEqual(fuel_db.log_price_run(LOG_ROW), 0)

    def test_nonfatal_on_error_and_never_prints_url(self):
        def boom():
            raise RuntimeError("connection failed")
        out = io.StringIO()
        with self.env(**{fuel_db.ENV_VAR: URL}), mock.patch.object(fuel_db, "_connect", boom), redirect_stdout(out):
            self.assertEqual(fuel_db.log_price_run(LOG_ROW), 0)
            self.assertEqual(fuel_db.log_prediction(PRED), 0)
            self.assertEqual(fuel_db.log_daily_cheapest("2026-12-03", "Costco", "07002", 3.9), 0)
        self.assertIn("Could not write", out.getvalue())
        self.assertNotIn("fake-connection-string", out.getvalue())
        self.assertNotIn("for-tests", out.getvalue())

    def test_strict_raises_for_the_import(self):
        def boom():
            raise RuntimeError("connection failed")
        with self.env(**{fuel_db.ENV_VAR: URL}), mock.patch.object(fuel_db, "_connect", boom), \
                self.assertRaises(RuntimeError):
            fuel_db.import_price_log([LOG_ROW])

    def test_price_log_mapping(self):
        r = fuel_db.price_log_row(LOG_ROW)
        self.assertEqual(len(r), len(fuel_db.PRICE_LOG_COLS))
        self.assertEqual(r[0], datetime(2026, 12, 3, 14, 5, tzinfo=fuel_db.ET))
        self.assertEqual(r[1:4], ("Thu", "NORMAL", "Costco"))
        self.assertEqual(r[5], Decimal("3.899"))
        self.assertIsNone(r[14])                        # blank Teterboro cell -> NULL
        self.assertEqual(r[-1], "no")

    def test_price_log_header_and_short_rows(self):
        self.assertIsNone(fuel_db.price_log_row(["Checked (ET)", "Day"]))
        self.assertEqual(len(fuel_db.price_log_row(["2026-12-03 14:05", "Thu"])), 17)

    def test_daily_mapping_from_sheet_text(self):
        self.assertEqual(fuel_db.daily_row("2026-12-03", "Costco", "07002", "$4.09"),
                         (date(2026, 12, 3), "Costco", "07002", Decimal("4.09")))
        self.assertIsNone(fuel_db.daily_row("Date", "Station", "ZIP", "Price"))   # header row

    def test_prediction_mapping_covers_every_field(self):
        self.assertEqual(fuel_db.PREDICTION_COLS, price_predictor.FIELDS)
        r = fuel_db.prediction_row(PRED)
        self.assertEqual(len(r), len(price_predictor.FIELDS))
        self.assertEqual(r[:2], (date(2026, 12, 2), date(2026, 12, 3)))
        self.assertIs(r[price_predictor.FIELDS.index("in_range")], False)
        self.assertIsNone(fuel_db.prediction_row({"made_on": "made_on", "target": "target"}))


if __name__ == "__main__":
    unittest.main()
