"""Offline tests for the Mac -> cloud gas hand-off and the dashboard data. Run: python -m unittest test_gas_snapshot"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import gas_dashboard as gd
import gas_snapshot as gs

def gas_tracker_deals():
    import gas_tracker
    return gas_tracker.DEALS_NOTE


def use_region(test, name):
    """Run a test against one region (the code reads the region once, at import)."""
    import gas_cadence, gas_region, gas_tracker
    reg = gas_region.REGIONS[name]
    for obj, attr, val in ((gas_tracker, "REGION", reg), (gas_tracker, "ZIP_CODES", reg["zip_codes"]),
                           (gas_tracker, "ZIP_META", reg["zip_meta"]), (gd, "COSTCOS", reg["costcos"]),
                           (gd, "NJ_COSTCO_ZIPS", reg["trend_costco_zips"]),
                           (gd, "_REGION", reg), (gas_cadence, "WEEKEND_MODES", reg["weekend_modes"])):
        p = mock.patch.object(obj, attr, val)
        p.start()
        test.addCleanup(p.stop)
    p = mock.patch.dict(os.environ, {"GAS_REGION": name})
    p.start()
    test.addCleanup(p.stop)


NOW = datetime(2026, 10, 29, 22, 30, tzinfo=timezone.utc)      # 6:30 PM ET


def station(name, zip_code, price, label=None, card="Citi Costco (4%)"):
    return {"name": name, "zip": zip_code, "city": "", "state": "", "area_label": label or zip_code,
            "distance": "N/A", "price": price, "formatted_price": f"${price:.2f}", "best_card": card,
            "net_price": round(price * 0.96, 2), "formatted_net_price": f"${price * 0.96:.2f}", "card_note": "",
            "stale": False, "last_updated": "Oct 29, 05:00 PM", "waze_link": "https://waze.com/x",
            "maps_link": "https://maps.google.com/x"}


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "gas_snapshot.json"

    def test_round_trip_and_age(self):
        gs.save([station("Shell", "06854", 4.09)], self.path, now=NOW)
        snap = gs.load(self.path)
        self.assertEqual(snap["stations"][0]["name"], "Shell")
        self.assertAlmostEqual(gs.age_hours(snap, NOW + timedelta(hours=2)), 2.0)

    def test_missing_or_corrupt_snapshot_is_infinitely_old(self):
        self.assertEqual(gs.age_hours(gs.load(self.path)), float("inf"))
        self.path.write_text("{not json")
        self.assertIsNone(gs.load(self.path))
        self.path.write_text(json.dumps({"fetched_at": "yesterday", "stations": []}))
        self.assertIsNone(gs.load(self.path))

    def test_pipeline_refuses_stale_snapshot_without_fetching(self):
        import gas_tracker
        gs.save([station("Shell", "06854", 4.09)], self.path, now=datetime.now(timezone.utc) - timedelta(hours=7))
        with mock.patch.dict(os.environ, {"GAS_SNAPSHOT": str(self.path)}), \
                mock.patch.object(gas_tracker, "fetch_gas_prices") as fetch, \
                mock.patch.object(gas_tracker, "log_to_sheets") as sheets:
            self.assertEqual(asyncio.run(gas_tracker.main()), 1)
        fetch.assert_not_called()
        sheets.assert_not_called()

    def test_old_prices_never_logged_or_shown(self):
        import gas_tracker
        old = station("Shell", "06854", 4.09)
        old["stale"] = True
        gs.save([old], self.path)
        with mock.patch.dict(os.environ, {"GAS_SNAPSHOT": str(self.path)}), \
                mock.patch.object(gas_tracker, "log_to_sheets") as sheets, \
                mock.patch.object(gas_tracker.gas_dashboard, "write") as board:
            self.assertEqual(asyncio.run(gas_tracker.main()), 0)       # overnight lull is not a failure
        sheets.assert_not_called()
        board.assert_not_called()

    def test_watchdog_exit_codes(self):
        with mock.patch.object(gs, "SNAPSHOT_PATH", self.path):
            self.assertEqual(gs.main(["check", "--max-age-h", "24"]), 1)          # never fetched
            gs.save([station("Shell", "06854", 4.09)], self.path)
            self.assertEqual(gs.main(["check", "--max-age-h", "24"]), 0)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        use_region(self, "nj")

    def history(self):
        rows = []
        for i in range(1, 100):
            d = (date(2026, 10, 29) - timedelta(days=i)).isoformat()
            rows += [{"date": d, "zip": "06854", "name": "Shell", "price": f"{4.20 + (i % 5) / 100:.3f}"},
                     {"date": d, "zip": "07002", "name": "Costco", "price": "3.890"},
                     {"date": d, "zip": "07002", "name": "BP", "price": "3.500"}]          # not Costco: excluded
        return rows

    def test_board_contents(self):
        stations = [station("Dave's", "06854", 4.09, "Norwalk (Home)"), station("Shell", "06854", 4.25, "Norwalk (Home)"),
                    station("Costco", "07002", 3.85, "Bayonne (Costco)")]
        board = gd.build(stations, NOW, self.history(), zip_order=["06854", "07002"],
                         prediction_lines=["Tomorrow: $4.08"], decision_note="no new low")
        self.assertEqual(board["best"]["name"], "Costco")
        self.assertEqual(board["home"]["cheapest"]["name"], "Dave's")
        self.assertEqual(board["home"]["low_90d"]["price"], 4.20)
        self.assertEqual(len(board["trend"]["norwalk"]), gd.TREND_DAYS)
        self.assertTrue(all(p[1] == 3.89 for p in board["trend"]["nj_costco"]))
        self.assertEqual([a["label"] for a in board["areas"]], ["Norwalk (Home)", "Bayonne (Costco)"])
        self.assertEqual(board["fetched_at"], "2026-10-29T22:30:00+00:00")
        costco = {c["zip"]: c for c in board["costco"]}
        self.assertEqual(costco["07002"]["net_price"], round(3.85 * 0.96, 2))
        self.assertNotIn("price", costco["10801"])                       # no Costco reported there

    def test_email_copy_drops_every_address(self):
        html = "<p>Commute Edition for me@northeastern.edu</p><p>from bot@gmail.com</p><p>$3.77 at Costco</p>"
        out = gd.scrub(html, private=["me@northeastern.edu"])
        self.assertNotIn("@", out)
        self.assertIn("$3.77 at Costco", out)

    def test_costco_coordinates_reach_the_board(self):
        bayonne = {**station("Costco", "07002", 3.85, "Bayonne (Costco)"), "lat": 40.6694, "lon": -74.1080}
        board = gd.build([bayonne], NOW, [], zip_order=["07002"])
        c = {c["zip"]: c for c in board["costco"]}["07002"]
        self.assertEqual((c["lat"], c["lon"]), (40.6694, -74.1080))

    def test_extra_costcos_are_listed_once(self):
        bayonne = {**station("Costco", "07002", 3.85, "Bayonne (Costco)"), "lat": 40.6694, "lon": -74.1080}
        same_seen_from_jc = {**station("Costco", "07306", 3.85, "Jersey City"), "lat": 40.6696, "lon": -74.1078,
                             "city": "Jersey City", "state": "NJ"}
        other = {**station("Costco Wholesale", "06901", 3.49, "Stamford"), "lat": 41.06, "lon": -73.53,
                 "city": "Stamford", "state": "CT"}
        no_coords = station("Costco", "06854", 3.59, "Norwalk (Home)")
        board = gd.build([bayonne, same_seen_from_jc, other, no_coords], NOW, [], zip_order=["07002"])
        wheres = [c["where"] for c in board["costco"]]
        self.assertEqual(wheres[:3], [w for _, w in gd.COSTCOS])          # the fixed three keep their place
        self.assertEqual(wheres[3:], ["near Stamford, CT"])               # Bayonne isn't repeated; no-coords skipped
        self.assertEqual(board["costco"][3]["price"], 3.49)

    def test_areas_keep_top_five_by_net_price(self):
        stations = [station(f"S{i}", "06854", 4.00 + i / 100, "Norwalk") for i in range(8, 0, -1)]
        area = gd.build(stations, NOW, [], zip_order=["06854"])["areas"][0]
        self.assertEqual([s["name"] for s in area["stations"]], ["S1", "S2", "S3", "S4", "S5"])


class ConciseEmailTests(unittest.TestCase):
    """Part C (Dec 2026): headline, best fill, outlook, top 5 with one link each, one short footer. NJ region."""

    def setUp(self):
        use_region(self, "nj")

    def stations(self):
        out = []
        for i in range(12):
            s = station(f"Pump{i}", "07002" if i % 3 else "06854", 3.20 + i / 50, f"Area {i}")
            s["state"] = "CT" if s["zip"] == "06854" else "NJ"
            out.append(s)
        return sorted(out, key=lambda s: s["net_price"])

    def render(self, mode="REGULAR", decision=None, outlook="weekly"):
        import gas_tracker
        import price_predictor as pp
        from types import SimpleNamespace
        o = SimpleNamespace(wf=SimpleNamespace(hit_rate=0.77, base_hit_rate=0.56), direction_ok=True,
                            expected_cents=-11.3, verdict="Buy only what you need — prices are likely to ease")
        made = {"predicted": "3.690", "low": "3.306", "high": "4.074"}
        learned = pp.Learned(0.0, -38.4, 38.4, 0.4, 48, 14.3, 0.667, 0.33)
        return gas_tracker.build_email_content(self.stations(), mode, o if outlook else None,
                                               pp.summary_lines(None, made, learned), decision=decision,
                                               learned=learned)

    def test_subjects_are_unchanged(self):
        self.assertEqual(self.render()[0], "⛽ Fuel Digest: Norwalk ↔ Jersey City Corridor (Volkswagen Passat (2013 SE))")
        self.assertTrue(self.render("FRIDAY_DEPARTURE")[0].startswith("⛽ Friday Commute: Norwalk → Jersey City (100% Toll-Free Route + Save ~$"))
        self.assertEqual(self.render("SUNDAY_RETURN")[0], "⛽ Sunday Return Alert: Fill Up in NJ & Toll-Minimized Route to Norwalk!")

    def test_body_is_short_with_top_five_and_one_link_each(self):
        for mode in ("REGULAR", "FRIDAY_DEPARTURE", "SUNDAY_RETURN"):
            _, text, html = self.render(mode)
            lines = [x for x in text.splitlines() if x.strip()]
            self.assertLessEqual(len(lines), 12, text)
            self.assertEqual(html.count('class="gb-row"'), 5)
            self.assertEqual(html.count("maps.google.com/x"), 5)
            self.assertEqual(text.count("maps.google.com/x"), 5)
            self.assertNotIn("waze", (text + html).lower())
            self.assertNotIn("Pump5", text)                      # 6th cheapest is not listed
            self.assertTrue(lines[1].startswith("Best fill: Pump1"))    # cheapest NJ, not the CT pump
            self.assertIn("best CT $", lines[1])
            self.assertIn("a tank", lines[1])

    def test_tomorrow_has_no_direction_and_footer_is_short(self):
        _, text, _ = self.render()
        lines = [x for x in text.splitlines() if x.strip()]
        self.assertEqual(lines[2], gas_tracker_deals())
        self.assertEqual(lines[3], "Next week (NY/NJ): likely down ~11¢/gal, so buy only what you need.")
        self.assertEqual(lines[4], "Tomorrow (Norwalk): ~$3.69 (80% range $3.31–$4.07), likely flat.")
        self.assertEqual(lines[-1], "Model: weekly call right 77% vs 56%; daily range held 67% (30 days).")
        self.assertLessEqual(len(lines[-1].split()), 15)
        self.assertLessEqual(len(self.render(outlook=None)[1].splitlines()[-1].split()), 15)

    def test_headline_says_why(self):
        import gas_cadence
        low = gas_cadence.Decision(True, "low", "Norwalk $3.690/gal is the lowest in 60 logged days (previous low $3.750)")
        self.assertTrue(self.render(decision=low)[1].startswith("New low: Norwalk $3.690/gal"))
        self.assertIn("avoid=tolls", self.render("SUNDAY_RETURN")[1].splitlines()[0])


class CtNyEmailTests(unittest.TestCase):
    """Default region from 2026-12-04: Costco gas near Norwalk/Milford CT and NY, 7-Eleven/Speedway deals note."""

    def setUp(self):
        use_region(self, "ct_ny")
        self.stations = sorted([
            station("Costco", "06460", 3.39, "Milford (Costco)"),
            station("Costco", "10801", 3.49, "New Rochelle (Costco)"),
            station("Speedway", "06854", 3.59, "Norwalk (Home)", card="Citi 4% / Amex 3%"),
            station("7-Eleven", "06901", 3.55, "Stamford (I-95)", card="Citi 4% / Amex 3%"),
            station("Shell", "06854", 3.65, "Norwalk (Home)", card="Citi 4% / Amex 3%"),
            station("Mobil", "10573", 3.70, "Port Chester (I-95)", card="Citi 4% / Amex 3%"),
            station("Sunoco", "10701", 3.75, "Yonkers", card="Citi 4% / Amex 3%"),
        ], key=lambda s: s["net_price"])
        for s in self.stations:
            s["state"] = "NY" if s["zip"].startswith("10") else "CT"

    def render(self, mode="REGULAR", stations=None):
        import gas_tracker
        return gas_tracker.build_email_content(stations or self.stations, mode)

    def test_region_lists_are_ct_ny_only(self):
        import gas_region
        reg = gas_region.REGIONS["ct_ny"]
        self.assertTrue({"06854", "06460", "06901", "10573", "10701", "10801"} <= set(reg["zip_codes"]))
        self.assertFalse([z for z in reg["zip_codes"] if z.startswith("07")])
        self.assertTrue({z for z, _ in reg["costcos"]} <= set(reg["zip_codes"]))
        self.assertEqual(gas_region.REGIONS["nj"]["zip_codes"][-1], "07002")      # NJ kept, just not selected

    def test_default_region_is_ct_ny_and_env_switches_back(self):
        import gas_region
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GAS_REGION", None)
            self.assertEqual(gas_region.name(), "ct_ny")
            os.environ["GAS_REGION"] = "NJ"
            self.assertEqual(gas_region.name(), "nj")
            os.environ["GAS_REGION"] = "bogus"
            self.assertEqual(gas_region.name(), "ct_ny")

    def test_digest_leads_with_costco_and_shows_brands_and_note(self):
        subject, text, html = self.render()
        lines = [x for x in text.splitlines() if x.strip()]
        self.assertIn("Norwalk · Milford · NY", subject)
        self.assertTrue(lines[1].startswith("Best Costco: Milford (Costco): $3.25 net"), lines[1])
        self.assertIn("Milford, CT $3.39", lines[2])
        self.assertIn("Brookfield, CT n/a", lines[2])
        self.assertIn("Speedway $3.59", lines[3])
        self.assertIn("7-Eleven $3.55", lines[3])
        self.assertEqual(lines[4], "Check the 7-Eleven (7Rewards) / Speedy Rewards app for your personal deals.")
        self.assertLessEqual(len(lines), 12, text)
        self.assertIn("Speedy Rewards app", html)
        self.assertNotRegex(text + html, r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b")           # no phone numbers

    def test_no_costco_price_falls_back_to_cheapest(self):
        rest = [s for s in self.stations if s["name"] != "Costco"]
        _, text, _ = self.render(stations=rest)
        self.assertIn("No current Costco price; cheapest is 7-Eleven", text)

    def test_friday_fillup_mode_and_commute_mode(self):
        import gas_tracker
        self.assertIn("Friday Fill-up", self.render("FRIDAY_FILLUP")[0])
        self.assertTrue(self.render("FRIDAY_FILLUP")[1].startswith("Friday fill-up check"))
        from datetime import datetime
        monday = datetime(2026, 12, 7, 10, 0, tzinfo=gas_tracker.ET)   # fixed clock: not a Friday-afternoon
        with mock.patch.dict(os.environ, {"COMMUTE_MODE": "sunday"}), \
                mock.patch.object(gas_tracker, "datetime") as dt:
            dt.now.return_value = monday
            self.assertEqual(gas_tracker.get_commute_mode(), "REGULAR")       # no Sunday NJ return
        with mock.patch.dict(os.environ, {"COMMUTE_MODE": "friday"}):
            self.assertEqual(gas_tracker.get_commute_mode(), "FRIDAY_FILLUP")

    def test_pipeline_ignores_snapshot_stations_outside_the_region(self):
        import gas_tracker
        path = Path(tempfile.mkdtemp()) / "gas_snapshot.json"
        gs.save([station("Costco", "07002", 3.45, "Bayonne (Costco)")], path)
        with mock.patch.dict(os.environ, {"GAS_SNAPSHOT": str(path)}), \
                mock.patch.object(gas_tracker, "log_to_sheets") as sheets:
            self.assertEqual(asyncio.run(gas_tracker.main()), 0)             # waiting for the PC's next fetch
        sheets.assert_not_called()

    def test_dashboard_costco_list_and_trend_label(self):
        board = gd.build(self.stations, NOW, [], zip_order=["06854", "06460"])
        self.assertEqual([c["where"] for c in board["costco"]],
                         ["Milford, CT", "Brookfield, CT", "Waterbury, CT", "New Rochelle, NY", "Nanuet, NY"])
        self.assertEqual(board["trend"]["costco_label"], "CT/NY Costco")
        self.assertNotIn("price", board["costco"][1])


if __name__ == "__main__":
    unittest.main()
