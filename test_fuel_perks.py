"""Offline tests for brand perks (Shell Fuel Rewards, bp + Prime) in the net price."""
import unittest
from datetime import date

import fuel_perks
import gas_tracker


class TestFuelPerks(unittest.TestCase):
    def test_shell_standing_5c_then_20c_on_dec20(self):
        self.assertEqual(fuel_perks.cents_off("Shell", date(2026, 12, 17)), 5)
        self.assertEqual(fuel_perks.cents_off("Shell", date(2026, 12, 20)), 20)
        self.assertEqual(fuel_perks.cents_off("Shell", date(2026, 12, 21)), 5)

    def test_bp_prime_10c_and_friday_20c_with_window(self):
        self.assertEqual(fuel_perks.cents_off("bp", date(2026, 12, 16)), 10)      # Wednesday
        self.assertEqual(fuel_perks.cents_off("BP", date(2026, 12, 18)), 20)      # Friday
        self.assertEqual(fuel_perks.cents_off("Amoco", date(2026, 12, 18)), 20)
        self.assertEqual(fuel_perks.cents_off("bp", date(2027, 2, 5)), 10)        # Friday after the promo ended

    def test_brand_match_is_whole_word(self):
        self.assertEqual(fuel_perks.cents_off("Bpx Gas", date(2026, 12, 16)), 0)
        self.assertEqual(fuel_perks.cents_off("Shelly's Garage", date(2026, 12, 16)), 0)
        self.assertEqual(fuel_perks.cents_off("Mobil", date(2026, 12, 20)), 0)

    def test_net_price_takes_perk_before_card_rate(self):
        # Shell $3.50 listed on 12/20: (3.50 - 0.20) x 0.96 = 3.168 -> 3.17
        opt = gas_tracker.get_card_optimization("Shell", 3.50, day=date(2026, 12, 20))
        self.assertEqual(opt["net_price"], 3.17)
        self.assertEqual(opt["perk_cents"], 20)
        self.assertIn("20¢", opt["perk_note"])
        costco = gas_tracker.get_card_optimization("Costco", 3.50, day=date(2026, 12, 20))
        self.assertEqual(costco["net_price"], 3.36)     # unchanged: no brand perk at Costco
        self.assertEqual(costco["perk_cents"], 0)

    def test_refresh_resorts_and_rewrites_old_snapshot_rows(self):
        old = [  # rows as an older fetcher saved them (no perk fields, net = listed x 0.96)
            {"name": "Mobil", "price": 3.30, "best_card": "Citi 4% / Amex 3%", "net_price": 3.17},
            {"name": "Shell", "price": 3.35, "best_card": "Citi 4% / Amex 3%", "net_price": 3.22},
        ]
        out = fuel_perks.refresh_stations(old, date(2026, 12, 20))
        self.assertEqual(out[0]["name"], "Shell")            # 3.15 x 0.96 = 3.02 beats Mobil 3.17
        self.assertEqual(out[0]["net_price"], 3.02)
        self.assertEqual(out[0]["formatted_net_price"], "$3.02")

    def test_upcoming_note_only_for_dated_offer(self):
        notes = fuel_perks.upcoming_notes(date(2026, 12, 16))
        self.assertEqual(len(notes), 1)
        self.assertIn("Dec 20", notes[0])
        self.assertIn("activate first", notes[0])
        self.assertEqual(fuel_perks.upcoming_notes(date(2026, 12, 20)), [])


if __name__ == "__main__":
    unittest.main()
