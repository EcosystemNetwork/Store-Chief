"""Brand roll-up and comparison. LOAR keeps every real channel."""

import os
import tempfile
import unittest
from pathlib import Path

from workshop.brands import brand_dashboard, compare_brands


class BrandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.db"
        self.previous = os.environ.get("WORKSHOP_LEDGER")
        os.environ["WORKSHOP_LEDGER"] = str(self.path)

    def tearDown(self):
        if self.previous is None:
            os.environ.pop("WORKSHOP_LEDGER", None)
        else:
            os.environ["WORKSHOP_LEDGER"] = self.previous
        self.tmp.cleanup()

    def test_loar_sums_normalized_metrics_and_a_range_drops_outside_days(self):
        board = brand_dashboard(self.path, "loar", mode="sample")
        totals = board["totals"]
        units = board["units"]
        self.assertEqual(totals["revenue"], round(sum(unit["revenue"] for unit in units), 2))
        self.assertEqual(totals["audience"], sum(unit["audience"] for unit in units))
        self.assertEqual(totals["views"], sum(unit["views"] for unit in units))
        self.assertEqual(totals["engagement"], sum(unit["engagement"] for unit in units))
        self.assertGreater(totals["orders"], 0)
        self.assertGreater(totals["audience"], 1000)
        self.assertTrue(board["top_products"])
        self.assertTrue(board["top_content"])
        self.assertTrue(board["timeline"])
        self.assertTrue(board["series"])
        youtube = next(row for row in board["sources"]["audience"] if row["unit_id"] == "youtube")
        self.assertEqual(youtube["source"], "api")
        self.assertEqual(youtube["value"], 1280)
        revenue_sources = {row["unit_id"]: row["source"] for row in board["sources"]["revenue"]}
        self.assertEqual(revenue_sources["store-chief"], "native")
        self.assertNotIn("sample-notes", {unit["id"] for unit in units})
        narrowed = brand_dashboard(self.path, "loar", since="2026-12-11", until="2026-12-11", mode="sample")
        self.assertLess(narrowed["totals"]["revenue"], totals["revenue"])

    def test_compare_brands_keeps_loar_ahead_of_the_sample(self):
        compared = compare_brands(self.path, ["loar", "sample-press"])
        self.assertEqual([brand["id"] for brand in compared["brands"]], ["loar", "sample-press"])
        self.assertGreater(compared["brands"][0]["profit"], compared["brands"][1]["profit"])
        self.assertGreater(compared["brands"][0]["audience"], compared["brands"][1]["audience"])
        self.assertIn("LOAR", compared["line"])
        sample = brand_dashboard(self.path, "sample-press", mode="sample")
        self.assertEqual(sample["totals"]["revenue"], 5)
        self.assertEqual(sample["sources"]["audience"][0]["source"], "manual")
