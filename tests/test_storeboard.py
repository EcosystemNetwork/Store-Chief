"""Linked-store count, live or snapshot product counts, and add or remove."""

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from workshop.server import make_server
from workshop.storeboard import add_store, board, remove_store, reset_for_tests, set_fetch_for_tests


class StoreBoardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = os.environ.get("WORKSHOP_LEDGER")
        os.environ["WORKSHOP_LEDGER"] = str(Path(self.tmp.name) / "ledger.db")
        self.env = {}
        for name in ("ETSY_ACCESS_TOKEN", "ETSY_KEYSTRING", "ETSY_SHOP_ID", "GUMROAD_ACCESS_TOKEN"):
            self.env[name] = os.environ.get(name)
            os.environ.pop(name, None)
        reset_for_tests()

    def tearDown(self):
        reset_for_tests()
        if self.previous is None:
            os.environ.pop("WORKSHOP_LEDGER", None)
        else:
            os.environ["WORKSHOP_LEDGER"] = self.previous
        for name, value in self.env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_snapshot_counts_are_labeled_and_missing_numbers_stay_missing(self):
        payload = board()
        by_id = {row["id"]: row for row in payload["connections"]}
        self.assertEqual(payload["linked_count"], 0)
        self.assertEqual(by_id["printables"]["connection"], "tracked by email")
        self.assertEqual(by_id["printables"]["products"], 0)
        self.assertEqual(by_id["printables"]["count_source"], "saved snapshot")
        self.assertEqual(by_id["cults3d"]["connection"], "not linked")
        self.assertEqual(by_id["cults3d"]["products"], 0)
        self.assertEqual(by_id["cults3d"]["empty_state"], "No products yet")
        self.assertTrue(by_id["cults3d"]["profile_url"].startswith("https://cults3d.com/"))
        self.assertIn("payout", by_id["cults3d"]["next_step"].lower())
        self.assertIn("etsy", {item["id"] for item in payload["platforms"]})
        self.assertIn("other", {item["id"] for item in payload["platforms"]})
        self.assertNotIn("wksec_", json.dumps(payload))

    def test_a_real_key_uses_the_live_count_and_a_failed_call_does_not_invent_one(self):
        os.environ["ETSY_ACCESS_TOKEN"] = "etsy-test-token-0123456789abcdef"
        os.environ["ETSY_KEYSTRING"] = "etsy-keystring-0123456789abcdef"
        os.environ["ETSY_SHOP_ID"] = "12345"

        def fetch(url, headers):
            self.assertIn("shops/12345/listings", url)
            self.assertTrue(headers["Authorization"].startswith("Bearer "))
            return 200, json.dumps({"count": 4}).encode()

        set_fetch_for_tests(fetch)
        payload = board()
        etsy = next(row for row in payload["connections"] if row["id"] == "etsy")
        self.assertEqual(etsy["connection"], "linked")
        self.assertEqual(etsy["products"], 4)
        self.assertEqual(etsy["count_source"], "live")
        self.assertEqual(payload["linked_count"], 1)
        self.assertNotIn("etsy-test-token", json.dumps(payload))

        def fail(url, headers):
            return 503, b""

        set_fetch_for_tests(fail)
        failed = board()
        etsy = next(row for row in failed["connections"] if row["id"] == "etsy")
        self.assertEqual(etsy["connection"], "linked")
        self.assertEqual(etsy["products"], 0)
        self.assertEqual(etsy["count_source"], "saved snapshot")
        self.assertEqual(etsy["empty_state"], "No products yet")

    def test_add_validates_and_remove_needs_confirm(self):
        with self.assertRaises(Exception):
            add_store({"platform_id": "etsy", "name": "LOAR Prints", "url": "http://evil.example/shop"})
        with self.assertRaises(Exception):
            add_store(
                {
                    "platform_id": "etsy",
                    "name": "LOAR Prints",
                    "url": "https://www.etsy.com/shop/loar",
                    "api_key": "should-not-be-stored",
                }
            )
        payload = add_store(
            {"platform_id": "etsy", "name": "LOAR Prints", "url": "https://www.etsy.com/shop/loar"}
        )
        added = next(row for row in payload["connections"] if row["name"] == "LOAR Prints")
        self.assertEqual(added["connection"], "waiting for key")
        self.assertEqual(added["secret_name"], "ETSY_ACCESS_TOKEN")
        self.assertEqual(added["products_label"], "not connected")
        self.assertNotIn("should-not-be-stored", json.dumps(payload))
        self.assertEqual(payload["linked_count"], 0)
        with self.assertRaises(Exception):
            remove_store(added["id"], False)
        still = board()
        self.assertTrue(any(row["id"] == added["id"] for row in still["connections"]))
        gone = remove_store(added["id"], True)
        self.assertFalse(any(row["id"] == added["id"] for row in gone["connections"]))
        emailed = add_store(
            {"platform_id": "other", "name": "Mail shop", "url": "https://example.com/shop"}
        )
        other = next(row for row in emailed["connections"] if row["name"] == "Mail shop")
        self.assertEqual(other["connection"], "tracked by email")
        self.assertEqual(other["secret_name"], "")

    def test_overview_does_not_invent_totals(self):
        from workshop.storeboard import overview

        payload = overview()
        self.assertEqual(payload["linked_count"], 0)
        self.assertEqual(payload["products"]["label"], "0")
        self.assertEqual(payload["sales_month"]["label"], "not connected")
        self.assertEqual(payload["recent_sales"], [])
        self.assertEqual(payload["social"]["youtube_label"], "not connected")
        blob = json.dumps(payload)
        self.assertNotIn("186", blob)
        self.assertNotIn("12480", blob)
        self.assertNotIn("Dragon Keep", blob)

    def test_snapshot_loads_from_the_bundle_when_the_database_is_down(self):
        from unittest.mock import patch

        from workshop import deskdb

        with patch.object(deskdb, "connect", side_effect=RuntimeError("down")):
            self.assertEqual(len(deskdb.load_units()), 24)
            self.assertGreaterEqual(len(deskdb.load_sellers()), 15)

    def test_snapshot_is_seeded_into_the_desk_database(self):
        from workshop.deskdb import connect

        with connect() as conn:
            units = conn.execute("SELECT COUNT(*) AS n FROM snapshot_units").fetchone()
            sellers = conn.execute(
                "SELECT COUNT(*) AS n FROM seller_accounts WHERE account_kind = 'seller'"
            ).fetchone()
            parked = conn.execute(
                "SELECT COUNT(*) AS n FROM seller_accounts WHERE account_kind = 'parked'"
            ).fetchone()
            sample = conn.execute(
                "SELECT payload FROM snapshot_units WHERE unit_id = 'x_loar_fun'"
            ).fetchone()
        self.assertEqual(units["n"], 24)
        self.assertEqual(sellers["n"], 15)
        self.assertEqual(parked["n"], 3)
        self.assertEqual(json.loads(sample["payload"])["followers_or_subscribers"], 178)

    def test_snapshot_has_every_unit_and_seller_account(self):
        import json
        from pathlib import Path

        from workshop.config import project_root
        from workshop.stores import load_stores

        root = project_root()
        units = json.loads((root / "workshop" / "data" / "loar_units.json").read_text(encoding="utf-8"))["units"]
        self.assertEqual(len(units), 24)
        self.assertEqual(len({row["unit_id"] for row in units}), 24)
        sellers = {
            "cults3d",
            "printables",
            "thangs",
            "patreon",
            "etsy",
            "cgtrader",
            "myminifactory",
            "kofi",
            "fab",
            "renderhub",
            "creative-market",
            "ebay",
            "mercari",
            "unity",
            "gumroad",
        }
        stored = {store["id"] for store in load_stores()}
        self.assertTrue(sellers <= stored)
        self.assertEqual(len(sellers), 15)
        parked = {"turbosquid", "daz", "makerworld"}
        self.assertTrue(parked <= stored)
        board_ids = {row["id"] for row in board()["connections"]}
        self.assertTrue({row["unit_id"] if row["unit_id"] not in {"creative_market", "unity_asset_store"} else ("creative-market" if row["unit_id"] == "creative_market" else "unity") for row in units} <= board_ids)
        for shop in ("cults3d", "kofi", "etsy", "gumroad", "printables"):
            row = next(item for item in board()["connections"] if item["id"] == shop)
            self.assertEqual(row["products"], 0)
            self.assertTrue(row["profile_url"].startswith("https://"))

    def test_http_add_is_for_a_signed_in_viewer_and_rejects_a_key(self):
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        previous = os.environ.get("CURSOR_APP_ID")
        try:
            body = json.dumps(
                {"platform_id": "etsy", "name": "Desk Shop", "url": "https://www.etsy.com/shop/desk"}
            ).encode()
            saved = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/stores",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(saved) as response:
                payload = json.load(response)
            self.assertTrue(any(row["name"] == "Desk Shop" for row in payload["connections"]))
            os.environ["CURSOR_APP_ID"] = "app_test_store_chief"
            from workshop.identity_gate import reset_for_tests as reset_identity

            reset_identity()
            blocked = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/stores",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": "Bearer secret-token"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(blocked)
            self.assertEqual(caught.exception.code, 401)
            self.assertNotIn(b"secret-token", caught.exception.read())
            with self.assertRaises(urllib.error.HTTPError) as unsigned:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview")
            self.assertEqual(unsigned.exception.code, 401)
            from workshop.admin_auth import issue_session

            cookie = f"store_chief_admin={issue_session()}"
            overview_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/overview",
                headers={"Cookie": cookie},
            )
            with urllib.request.urlopen(overview_req) as response:
                overview = json.load(response)
            self.assertEqual(response.status, 200)
            self.assertIn("linked_count", overview)
            self.assertGreaterEqual(len(overview["social"]["accounts"]), 24)
            stores_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/stores",
                headers={"Cookie": cookie},
            )
            with urllib.request.urlopen(stores_req) as response:
                self.assertEqual(response.status, 200)
            commerce_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/commerce",
                headers={"Cookie": cookie},
            )
            with urllib.request.urlopen(commerce_req) as response:
                self.assertEqual(response.status, 200)
        finally:
            server.shutdown()
            server.server_close()
            if previous is None:
                os.environ.pop("CURSOR_APP_ID", None)
            else:
                os.environ["CURSOR_APP_ID"] = previous
