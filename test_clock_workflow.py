"""The weekend catch-up clock is a PC push of data/clock_ping.txt, not a GitHub cron.
Run: python -m unittest test_clock_workflow"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).with_name(".github") / "workflows" / "schedule.yml"


class ClockWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_clock_ping_is_a_push_trigger(self):
        push = re.search(r"push:\n(?:.*\n)*?\s+paths:\s*\[(.*?)\]", self.text)
        self.assertIsNotNone(push, "push.paths not found")
        self.assertIn("data/clock_ping.txt", push.group(1))
        self.assertIn("data/gas_snapshot.json", push.group(1))

    def test_unreliable_catchup_cron_is_gone(self):
        self.assertNotIn("30 17,20 * * 5,0", self.text)

    def test_daily_watchdog_cron_remains(self):
        self.assertIn("0 14 * * *", self.text)

    def test_catchup_flag_is_driven_by_the_clock_step(self):
        self.assertIn("id: clock", self.text)
        self.assertIn("data/clock_ping.txt", self.text)
        self.assertIn("${{ steps.clock.outputs.catchup }}", self.text)


if __name__ == "__main__":
    unittest.main()
