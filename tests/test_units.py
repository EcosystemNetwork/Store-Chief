"""Business units, daily snapshots, and per-unit profit."""

import os
import tempfile
import unittest
from pathlib import Path

from workshop.advisor import brief
from workshop.units import dashboard, list_business_units, rollup, unit_analytics, unit_pnl


class UnitTests(unittest.TestCase):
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

    def test_each_channel_is_its_own_unit_and_the_rollup_does_not_double_count(self):
        board = list_business_units(self.path)
        ids = {unit["id"] for unit in board["units"]}
        self.assertIn("store-chief", ids)
        self.assertIn("youtube", ids)
        self.assertIn("x-loar", ids)
        self.assertIn("x-bags", ids)
        self.assertIn("tiktok", ids)
        self.assertIn("tiktok-shop", ids)
        self.assertIn("etsy", ids)
        self.assertEqual(next(unit["brand_id"] for unit in board["units"] if unit["id"] == "youtube"), "loar")
        self.assertEqual(next(unit["brand_id"] for unit in board["units"] if unit["id"] == "store-chief"), "loar")
        self.assertTrue(all(unit["group"] == "LOAR" for unit in board["units"] if unit["brand_id"] == "loar"))
        shop = next(unit for unit in board["units"] if unit["id"] == "store-chief")
        youtube = next(unit for unit in board["units"] if unit["id"] == "youtube")
        self.assertGreater(shop["income"], 0)
        self.assertEqual(youtube["influenced_sales"], 8)
        self.assertNotEqual(youtube["income"], shop["income"])
        totals = rollup(self.path)
        self.assertEqual(totals["income"], round(sum(unit["income"] for unit in board["units"]), 2))
        self.assertEqual(totals["profit"], round(totals["income"] - totals["costs"], 2))
        losing = [unit for unit in board["units"] if unit["profit"] < 0]
        self.assertTrue(losing)

    def test_analytics_labels_and_pnl_streams(self):
        youtube = unit_analytics(self.path, "youtube")
        sources = {metric["name"]: metric["source"] for metric in youtube["metrics"]}
        self.assertEqual(sources["views"], "api")
        self.assertEqual(sources["watch_minutes"], "api")
        self.assertEqual(sources["ctr"], "reporting-api")
        self.assertEqual(sources["estimated_revenue"], "api")
        self.assertEqual(sources["rpm"], "derived")
        self.assertGreaterEqual(len(youtube["series"]), 7)
        books = unit_pnl(self.path, "youtube")
        self.assertGreater(books["sponsorships"], 0)
        self.assertGreater(books["ad_revenue"], 0)
        self.assertGreater(books["tools"], 0)
        self.assertGreater(books["profit"], 0)
        self.assertIsNotNone(books["margin"])
        payouts = {metric["name"]: metric["source"] for metric in unit_analytics(self.path, "x-loar")["metrics"]}
        self.assertEqual(payouts["creator_payouts"], "manual")
        self.assertEqual(payouts["impressions"], "api")
        rewards = {metric["name"]: metric["source"] for metric in unit_analytics(self.path, "tiktok")["metrics"]}
        self.assertEqual(rewards["creator_rewards"], "manual")
        self.assertEqual(rewards["views"], "api")
        instagram = unit_pnl(self.path, "instagram")
        self.assertLess(instagram["profit"], 0)
        self.assertGreater(instagram["contractors"], 0)
        note = brief(self.path)
        self.assertIn("strongest profit", note["summary"])
        self.assertIn("weakest", note["summary"])
        home = dashboard(self.path)
        self.assertGreaterEqual(len(home["series"]), 1)
        self.assertTrue(home["top_content"])
