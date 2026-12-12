"""Real LOAR snapshot. Missing numbers stay missing."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from workshop.brands import brand_dashboard
from workshop.config import project_root
from workshop.realdata import import_units, real_dashboard

ROOT = project_root()
JSON_FILE = ROOT / "workshop" / "data" / "loar_units.json"


class RealUnitTests(unittest.TestCase):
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

    def test_real_brand_keeps_nulls_and_can_leave_out_owner_accounts(self):
        board = brand_dashboard(self.path, "loar")
        self.assertEqual(board["mode"], "real")
        ids = {unit["id"] for unit in board["units"]}
        self.assertIn("x_loar_fun", ids)
        self.assertIn("youtube_ericnans", ids)
        self.assertIn("tiktok_gotbagsofcrypto", ids)
        self.assertIn("telegram_loar", ids)
        self.assertIn("lens_loar_fun", ids)
        self.assertIn("github_loar", ids)
        self.assertIn("website_loar_fun", ids)
        self.assertIn("pumpfun_loar_token", ids)
        self.assertIn("cults3d", ids)
        self.assertIn("etsy", ids)
        self.assertIn("ebay", ids)
        self.assertEqual(len(board["units"]), 24)
        owners = {unit["id"] for unit in board["units"] if unit["personal"]}
        self.assertEqual(owners, {"x_gotbagsofcrypto", "youtube_ericnans", "tiktok_gotbagsofcrypto"})
        self.assertFalse(board["totals"]["revenue"]["available"])
        self.assertIsNone(board["totals"]["revenue"]["value"])
        self.assertIn("key", board["totals"]["revenue"]["hint"].lower())
        website = next(unit for unit in board["units"] if unit["id"] == "website_loar_fun")
        self.assertFalse(website["audience"]["available"])
        self.assertNotEqual(website["audience"]["value"], 0)
        lens = next(unit for unit in board["units"] if unit["id"] == "lens_loar_fun")
        self.assertEqual(lens["audience"]["value"], 0)
        loar_x = next(unit for unit in board["units"] if unit["id"] == "x_loar_fun")
        self.assertEqual(loar_x["audience"]["value"], 178)
        without = board["totals"]["audience"]["value"]
        with_owners = real_dashboard(self.path, include_personal=True)["totals"]["audience"]["value"]
        self.assertEqual(with_owners - without, 1164 + 14 + 12)
        blob = json.dumps(board)
        self.assertNotIn("gmail.com", blob)
        self.assertNotIn("wksec_", blob)

    def test_import_script_loads_json_and_csv(self):
        first = import_units(JSON_FILE, self.path)
        self.assertEqual(first["imported"], 24)
        self.assertEqual(first["day"], "2026-12-12")
        csv_file = ROOT / "workshop" / "data" / "loar_units.csv"
        if not csv_file.is_file():
            self.skipTest("csv copy is optional")
        second = import_units(csv_file, self.path)
        self.assertEqual(second["imported"], 24)
        proc = subprocess.run(
            [sys.executable, "-m", "workshop", "import-units", str(JSON_FILE)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "WORKSHOP_LEDGER": str(self.path)},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("24", proc.stdout)
        self.assertNotIn("gmail.com", proc.stdout)
