import json
import os
import shutil
import stat
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from workshop.brief import parse_brief
from workshop.catalog import CatalogError, load_fixture, normalize_shopify_payload, shopify_products_url
from workshop.config import ALL_SECRET_NAMES, POLICY, project_root
from workshop.leakcheck import find_leaks, leak_line
from workshop.orchestrator import execute
from workshop.pricing import decide
from workshop.secrets import SecretError, Vault, child_env, fetch_op_secrets
from workshop.server import make_server, reset_desk
from workshop.storefront import render_index

ROOT = project_root()
SENTINEL = "wksec_parent_should_not_leak_xx"


class BriefTests(unittest.TestCase):
    def test_price_cap_and_gaming_keywords(self):
        parsed = parse_brief("holiday gifts for gamers under $50")
        self.assertEqual(parsed["price_cap"], 50.0)
        self.assertIn("gaming", parsed["keywords"])
        self.assertIn("electronics", parsed["categories"])

    def test_jacket_cap(self):
        parsed = parse_brief("winter jackets under $60")
        self.assertEqual(parsed["price_cap"], 60.0)
        self.assertIn("jacket", parsed["keywords"])
        self.assertIn("men's clothing", parsed["categories"])

    def test_rejects_empty_and_long_briefs(self):
        with self.assertRaises(ValueError):
            parse_brief("   ")
        with self.assertRaises(ValueError):
            parse_brief("gifts " * 80)


class PricingTests(unittest.TestCase):
    def test_gaming_drive_cannot_clear_the_cap(self):
        product = next(item for item in load_fixture() if item["id"] == "12")
        decision = decide(product, 50)
        self.assertEqual(decision["action"], "exclude")
        self.assertGreater(decision["floor_price"], 50)
        self.assertLess(decision["competitor_price"], decision["floor_price"])
        self.assertIsNone(decision["final_price"])

    def test_floor_hold_stays_sellable(self):
        product = next(item for item in load_fixture() if item["id"] == "2")
        decision = decide(product, 50)
        self.assertEqual(decision["action"], "hold_floor")
        self.assertGreaterEqual(decision["final_price"], decision["floor_price"])
        self.assertLessEqual(decision["final_price"], 50)


class SecretTests(unittest.TestCase):
    def test_child_env_is_least_privilege(self):
        vault = Vault(
            {
                "XAI_API_KEY": "wksec_model_key_should_not_spread",
                "CATALOG_API_KEY": "wksec_catalog_only_12345678",
                "SHOPIFY_ADMIN_TOKEN": "wksec_shopify_only_12345678",
                "COMPETITOR_API_KEY": "wksec_competitor_only_123456",
                "ORDER_WEBHOOK_SECRET": "wksec_order_hook_only_123456",
                "MARKET_DATA_API_KEY": "wksec_market_only_123456789",
            },
            "test",
        )
        previous = os.environ.get("XAI_API_KEY")
        os.environ["XAI_API_KEY"] = SENTINEL
        try:
            sourcing = child_env("sourcing", vault, {"WORKSHOP_MODE": "demo", "CATALOG_SOURCE": "fixture"})
            chief = child_env("chief", vault, {"WORKSHOP_MODE": "demo"})
            gateway = child_env("model-gateway", vault, {"WORKSHOP_MODE": "demo", "LLM_MODEL": "grok-4.7"})
        finally:
            if previous is None:
                os.environ.pop("XAI_API_KEY", None)
            else:
                os.environ["XAI_API_KEY"] = previous
        self.assertNotIn("XAI_API_KEY", sourcing)
        self.assertNotIn("COMPETITOR_API_KEY", sourcing)
        self.assertEqual(sourcing["CATALOG_API_KEY"], vault.values["CATALOG_API_KEY"])
        self.assertEqual(sourcing["SHOPIFY_ADMIN_TOKEN"], vault.values["SHOPIFY_ADMIN_TOKEN"])
        for name in ALL_SECRET_NAMES:
            self.assertNotIn(name, chief)
        self.assertEqual(set(gateway) & set(ALL_SECRET_NAMES), {"XAI_API_KEY"})
        self.assertNotIn(SENTINEL, json.dumps(sourcing))
        self.assertNotIn(SENTINEL, json.dumps(chief))

    def test_rejects_secret_as_plain_config(self):
        vault = Vault({}, "test")
        with self.assertRaises(SecretError):
            child_env("chief", vault, {"XAI_API_KEY": "nope-not-a-real-secret"})

    def test_environment_id_is_not_a_shell(self):
        with self.assertRaises(ValueError):
            fetch_op_secrets("env id; touch /tmp/workshop-pwn", ["XAI_API_KEY"])

    def test_op_run_loads_values_without_logging_them(self):
        secret = "wksec_from_op_run_value_12345678"
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "op"
            binary.write_text(
                "#!/bin/sh\n"
                "while [ $# -gt 0 ]; do\n"
                '  if [ "$1" = "--" ]; then shift; break; fi\n'
                "  shift\n"
                "done\n"
                f"export CATALOG_API_KEY='{secret}'\n"
                'exec "$@"\n',
                encoding="utf-8",
            )
            binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
            previous = os.environ.get("PATH", "")
            os.environ["PATH"] = tmp + os.pathsep + previous
            try:
                loaded = fetch_op_secrets("workshopdemo", ["CATALOG_API_KEY", "XAI_API_KEY"])
            finally:
                os.environ["PATH"] = previous
        self.assertEqual(loaded["CATALOG_API_KEY"], secret)
        self.assertNotIn("XAI_API_KEY", loaded)

    def test_op_failure_does_not_echo_stderr(self):
        secret = "wksec_stderr_must_not_surface_123"
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "op"
            binary.write_text(
                "#!/bin/sh\n"
                f"echo '{secret}' >&2\n"
                "exit 1\n",
                encoding="utf-8",
            )
            binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
            previous = os.environ.get("PATH", "")
            os.environ["PATH"] = tmp + os.pathsep + previous
            try:
                with self.assertRaises(SecretError) as caught:
                    fetch_op_secrets("workshopdemo", ["CATALOG_API_KEY"])
            finally:
                os.environ["PATH"] = previous
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotIn("wksec_", str(caught.exception))


class LeakTests(unittest.TestCase):
    def test_counts_a_planted_value_and_a_clean_output(self):
        value = "wksec_planted_value_123456"
        leaks = find_leaks([("builder", f"oops {value}")], {"XAI_API_KEY": value})
        self.assertEqual(len(leaks), 1)
        self.assertEqual(leaks[0]["name"], "XAI_API_KEY")
        self.assertEqual(leaks[0]["agents"], ["builder"])
        self.assertEqual(leak_line(1), "secrets leaked: 1")
        self.assertEqual(find_leaks([("builder", "clean log")], {"XAI_API_KEY": value}), [])
        self.assertEqual(leak_line(0), "secrets leaked: 0")

    def test_short_values_are_not_scanned(self):
        self.assertEqual(find_leaks([("ops", "short")], {"ORDER_WEBHOOK_SECRET": "short"}), [])


class StoreTests(unittest.TestCase):
    def test_catalog_text_is_escaped(self):
        page = render_index(
            "ab" * 16,
            "Headline",
            "Subhead",
            [
                {
                    "id": "4",
                    "title": "<script>alert(1)</script>",
                    "category": "men's clothing",
                    "blurb": "a&b",
                    "final_price": 5,
                    "list_price": 9,
                    "image": "javascript:alert(1)",
                }
            ],
        )
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("a&amp;b", page)
        self.assertNotIn("javascript:alert", page)

    def test_shopify_domain_is_allowlisted(self):
        url = shopify_products_url("demo-shop.myshopify.com")
        self.assertEqual(url, "https://demo-shop.myshopify.com/admin/api/2024-10/products.json?limit=50")
        for bad in ("https://evil.com", "demo-shop.myshopify.com.evil.com", "shop.example.com"):
            with self.assertRaises(CatalogError):
                shopify_products_url(bad)
        products = normalize_shopify_payload(
            {
                "products": [
                    {
                        "id": 5,
                        "title": "Wool coat",
                        "body_html": "<script>alert(1)</script> Warm wool",
                        "product_type": "Coats",
                        "image": {"src": "https://cdn.shopify.com/coat.jpg"},
                        "variants": [{"price": "40.00"}],
                    }
                ]
            }
        )
        self.assertEqual(products[0]["title"], "Wool coat")
        self.assertNotIn("<script>", products[0]["description"])
        self.assertIn("Warm wool", products[0]["description"])


class DeskFlowTests(unittest.TestCase):
    def _run(self, brief: str, **kwargs):
        tmp = tempfile.mkdtemp(prefix="workshop-")
        self.addCleanup(shutil.rmtree, tmp, True)
        return execute(brief, "demo", catalog_source="fixture", runs_dir=Path(tmp), **kwargs)

    def test_gamer_brief_end_to_end(self):
        result = self._run("holiday gifts for gamers under $50")
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["leak"]["secrets_leaked"], 0)
        self.assertEqual(result["leak_line"], "secrets leaked: 0")
        self.assertEqual(result["secret_source"], "demo-sentinels")
        self.assertTrue(result["accepted"])
        self.assertTrue(any(item["id"] == "12" and item["action"] == "exclude" for item in result["conflicts"]))
        self.assertTrue(any(item["action"] == "hold_floor" for item in result["accepted"]))
        self.assertTrue(any(item["action"] == "accept" for item in result["accepted"]))
        self.assertIn("adjacent", result["note"])
        rows = {row["agent"]: row for row in result["matrix"]}
        self.assertEqual(rows["chief"]["seen"], [])
        self.assertEqual(rows["builder"]["seen"], [])
        self.assertEqual(rows["model-gateway"]["seen"], ["XAI_API_KEY"])
        self.assertEqual(rows["demand"]["seen"], ["MARKET_DATA_API_KEY"])
        self.assertEqual(rows["pricing"]["seen"], ["COMPETITOR_API_KEY"])
        self.assertEqual(rows["ops"]["seen"], ["ORDER_WEBHOOK_SECRET"])
        self.assertIn("CATALOG_API_KEY", rows["sourcing"]["seen"])
        self.assertNotIn("XAI_API_KEY", rows["sourcing"]["seen"])
        self.assertNotIn("COMPETITOR_API_KEY", rows["demand"]["seen"])
        store = Path(result["store_dir"])
        index = (store / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("wksec_", index)
        self.assertNotIn("WD 4TB Gaming Drive", index)
        self.assertIn("adjacent", index)
        self.assertTrue((store / "cart.html").is_file())
        self.assertTrue((store / "orders.html").is_file())
        self.assertIn("WO-1001", (store / "orders.html").read_text(encoding="utf-8"))
        self.assertFalse((store / "products" / "p-12.html").exists())
        report = (store.parent / "report.json").read_text(encoding="utf-8")
        self.assertNotIn("wksec_", report)
        self.assertIn("secrets leaked: 0", report)
        for path in store.rglob("*"):
            if path.is_file():
                self.assertNotIn("wksec_", path.read_text(encoding="utf-8", errors="replace"))

    def test_jacket_brief_keeps_the_cotton_jacket(self):
        result = self._run("winter jackets under $60")
        accepted = {item["id"]: item for item in result["accepted"]}
        self.assertIn("3", accepted)
        self.assertLessEqual(accepted["3"]["final_price"], 60)
        self.assertGreaterEqual(accepted["3"]["final_price"], accepted["3"]["list_price"] * 0.5)
        self.assertIn("match the brief", result["note"])
        self.assertEqual(result["leak_line"], "secrets leaked: 0")


class LiveModelTests(unittest.TestCase):
    def test_live_call_uses_the_key_and_does_not_print_it(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                body = self.rfile.read(length)
                seen.append((self.headers.get("Authorization"), body))
                content = json.dumps(
                    {
                        "audience": "People buying gifts for players",
                        "summary": "Gift demand is real, and the cap is doing the filtering.",
                        "demand_score": 77,
                        "headline": "Gamer gifts under fifty",
                        "subhead": "Ignored on purpose",
                        "blurbs": {},
                    }
                )
                payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, fmt, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        key = "wksec_live_model_key_123456789"
        previous = os.environ.get("XAI_API_KEY")
        os.environ["XAI_API_KEY"] = key
        tmp = tempfile.mkdtemp(prefix="workshop-live-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        try:
            demo = execute(
                "holiday gifts for gamers under $50",
                "demo",
                catalog_source="fixture",
                runs_dir=Path(tmp) / "demo",
                llm_base_url=f"http://127.0.0.1:{port}/v1",
            )
            self.assertEqual(seen, [])
            self.assertIsNone(demo["demand"]["model_note"])
            live = execute(
                "holiday gifts for gamers under $50",
                "live",
                catalog_source="fixture",
                runs_dir=Path(tmp) / "live",
                llm_base_url=f"http://127.0.0.1:{port}/v1",
                llm_model="grok-4.7",
            )
        finally:
            if previous is None:
                os.environ.pop("XAI_API_KEY", None)
            else:
                os.environ["XAI_API_KEY"] = previous
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(header == f"Bearer {key}" for header, _body in seen))
        self.assertTrue(all(key.encode("utf-8") not in body for _header, body in seen))
        self.assertEqual(live["demand"]["model_note"], "Gift demand is real, and the cap is doing the filtering.")
        self.assertEqual(live["copy"]["headline"], "Gamer gifts under fifty")
        self.assertNotEqual(live["copy"]["subhead"], "Ignored on purpose")
        self.assertEqual(live["leak_line"], "secrets leaked: 0")
        report = Path(live["store_dir"]).parent.joinpath("report.json").read_text(encoding="utf-8")
        self.assertNotIn(key, report)
        rows = {row["agent"]: row for row in live["matrix"]}
        self.assertEqual(rows["model-gateway"]["seen"], ["XAI_API_KEY"])
        self.assertNotIn("XAI_API_KEY", rows["sourcing"]["seen"])
        self.assertEqual(rows["chief"]["seen"], [])


class ServerTests(unittest.TestCase):
    def test_http_demo_run_and_path_guard(self):
        reset_desk()
        tmp = tempfile.mkdtemp(prefix="workshop-http-")
        previous_runs = os.environ.get("WORKSHOP_RUNS_DIR")
        previous_source = os.environ.get("CATALOG_SOURCE")
        os.environ["WORKSHOP_RUNS_DIR"] = tmp
        os.environ["CATALOG_SOURCE"] = "fixture"
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/policy") as policy_req:
                policy = json.load(policy_req)
            names = [secret for agent in policy["agents"] for secret in agent["secrets"]]
            self.assertIn("XAI_API_KEY", names)
            self.assertNotIn("wksec_", json.dumps(policy))
            self.assertFalse(policy["live_enabled"])
            body = json.dumps({"brief": "holiday gifts for gamers under $50", "mode": "live"}).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/runs",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 202)
                started = json.load(response)
            self.assertEqual(len(started["id"]), 32)
            import time

            deadline = time.monotonic() + 60
            run = None
            while time.monotonic() < deadline:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs/{started['id']}") as response:
                    run = json.load(response)
                if run.get("status") != "running":
                    break
                time.sleep(0.3)
            self.assertIsNotNone(run)
            self.assertEqual(run["status"], "done")
            self.assertEqual(run["mode"], "demo")
            self.assertEqual(run["leak_line"], "secrets leaked: 0")
            self.assertNotIn("store_dir", run)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{run['store_path']}") as response:
                page = response.read().decode("utf-8")
            self.assertIn("adjacent", page)
            self.assertNotIn("wksec_", page)
            import http.client

            connection = http.client.HTTPConnection("127.0.0.1", port)
            connection.request("GET", f"/runs/{started['id']}/store/../report.json")
            blocked = connection.getresponse()
            blocked_body = blocked.read()
            self.assertEqual(blocked.status, 404)
            self.assertNotIn(b"signoff", blocked_body)
            empty = json.dumps({"brief": "   "}).encode("utf-8")
            bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/runs",
                data=empty,
                headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(bad)
            self.assertEqual(caught.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()
            if previous_runs is None:
                os.environ.pop("WORKSHOP_RUNS_DIR", None)
            else:
                os.environ["WORKSHOP_RUNS_DIR"] = previous_runs
            if previous_source is None:
                os.environ.pop("CATALOG_SOURCE", None)
            else:
                os.environ["CATALOG_SOURCE"] = previous_source
            reset_desk()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_snapshot_and_saved_runs_require_a_signed_in_viewer(self):
        from workshop.server import public_run_view

        view = public_run_view(
            {
                "signoff": "Ready",
                "store_path": "/runs/abc/store/index.html",
                "store_dir": "/tmp/private-run",
                "secret_source": "vault",
                "secret_notes": "do not show",
                "leak": {"secrets_leaked": 0, "line": "secrets leaked: 0", "findings": ["XAI_API_KEY"]},
            }
        )
        self.assertEqual(view["signoff"], "Ready")
        self.assertNotIn("store_dir", view)
        self.assertNotIn("secret_source", view)
        self.assertNotIn("secret_notes", view)
        self.assertNotIn("findings", json.dumps(view))
        self.assertNotIn("XAI_API_KEY", json.dumps(view))
        previous = os.environ.get("CURSOR_APP_ID")
        os.environ["CURSOR_APP_ID"] = "app_test_store_chief"
        from workshop.identity_gate import reset_for_tests as reset_identity

        reset_identity()
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            for path in ("/snapshot.json", "/runs/" + ("ab" * 16) + "/store/index.html"):
                request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request)
                body = caught.exception.read()
                self.assertEqual(caught.exception.code, 401, path)
                self.assertNotIn(b"store_dir", body)
                self.assertNotIn(b"secret_notes", body)
        finally:
            server.shutdown()
            server.server_close()
            if previous is None:
                os.environ.pop("CURSOR_APP_ID", None)
            else:
                os.environ["CURSOR_APP_ID"] = previous
            reset_identity()

    def test_kofi_webhook_is_rate_limited(self):
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        body = json.dumps({"verification_token": "nope", "type": "Donation"}).encode()
        try:
            for _ in range(30):
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/kofi",
                    data=body,
                    headers={"Content-Type": "application/json", "X-Forwarded-For": "203.0.113.80"},
                )
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request)
                self.assertEqual(caught.exception.code, 401)
            blocked = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/kofi",
                data=body,
                headers={"Content-Type": "application/json", "X-Forwarded-For": "203.0.113.80"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(blocked)
            self.assertEqual(caught.exception.code, 429)
        finally:
            server.shutdown()
            server.server_close()
            reset_desk()


class PolicyPageTests(unittest.TestCase):
    def test_desk_names_every_secret_and_the_meter(self):
        page = (ROOT / "workshop" / "web" / "index.html").read_text(encoding="utf-8")
        for names in POLICY.values():
            for name in names:
                self.assertIn(name, page)
        self.assertIn("secrets leaked", page)
        self.assertNotIn("wksec_", page)


class LoarStoreTests(unittest.TestCase):
    def test_records_cover_every_shop_without_credentials(self):
        from workshop.listings import draft_listing, store_brief
        from workshop.stores import load_brand, load_stores, sign_in_label

        stores = load_stores()
        ids = {store["id"] for store in stores}
        self.assertEqual(
            ids,
            {
                "cults3d",
                "printables",
                "thangs",
                "cgtrader",
                "myminifactory",
                "kofi",
                "mercari",
                "unity",
                "patreon",
                "etsy",
                "creative-market",
                "fab",
                "renderhub",
                "ebay",
                "gumroad",
                "turbosquid",
                "daz",
                "makerworld",
                "shopify",
            },
        )
        brand = load_brand()
        self.assertEqual(brand["tagline"], "Create cinematic universes with AI. Own them on-chain.")
        self.assertEqual(brand["colors"]["background"], "#1A1610")
        self.assertEqual(brand["fonts"]["heading"], "Fraunces")
        self.assertEqual(brand["fonts"]["body"], "DM Sans")
        blob = json.dumps({"stores": stores, "brand": brand}).lower()
        self.assertNotIn("gmail.com", blob)
        self.assertNotIn("password", blob)
        self.assertNotIn("theemasterclaw@", blob)
        by_id = {store["id"]: store for store in stores}
        self.assertEqual(by_id["etsy"]["status"], "setup")
        self.assertEqual(by_id["etsy"]["handle"], "LOARfun")
        self.assertTrue(any("payout" in item.lower() or "bank" in item.lower() for item in by_id["etsy"]["blockers"]))
        self.assertEqual(by_id["fab"]["status"], "not_created")
        self.assertEqual(by_id["renderhub"]["status"], "not_created")
        self.assertEqual(by_id["patreon"]["status"], "unpublished")
        self.assertEqual(by_id["cults3d"]["url"], "https://cults3d.com/en/users/LOAR")
        self.assertEqual(by_id["gumroad"]["secret_names"], ["LOAR_GUMROAD_LOGIN"])
        self.assertIn("LOAR_GUMROAD_LOGIN", sign_in_label(by_id["gumroad"]))
        self.assertIn("No password", sign_in_label(by_id["cults3d"]))
        self.assertEqual(by_id["turbosquid"]["status"], "parked")
        parked = draft_listing(by_id["turbosquid"], brand)
        self.assertFalse(parked["paste_ready"])
        self.assertTrue(parked["draft"])
        self.assertFalse(parked["posted"])
        listing = draft_listing(by_id["printables"], brand)
        self.assertTrue(listing["draft"])
        self.assertFalse(listing["posted"])
        self.assertGreaterEqual(listing["price"], 5)
        self.assertIn("STL file", listing["tags"])
        self.assertIn("3D printable", listing["description"])
        self.assertTrue(any(image["width"] == 1000 for image in listing["images"]))
        self.assertIn("Cults3D", store_brief("cults3d"))
        etsy = draft_listing(by_id["etsy"], brand)
        self.assertIn("Welcome to LOAR", etsy["description"])
        self.assertTrue(any(image["width"] == 2000 for image in etsy["images"]))

    def test_store_run_is_a_branded_draft(self):
        tmp = tempfile.mkdtemp(prefix="workshop-loar-")
        self.addCleanup(shutil.rmtree, tmp, True)
        result = execute("LOAR draft a 3D printable mini for Cults3D", "demo", store_id="cults3d", runs_dir=Path(tmp))
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["leak_line"], "secrets leaked: 0")
        self.assertEqual(result["loar_store"]["platform"], "Cults3D")
        self.assertEqual(result["catalog"]["source"], "loar")
        self.assertTrue(result["listing"]["draft"])
        self.assertFalse(result["listing"]["posted"])
        self.assertEqual([item["id"] for item in result["accepted"]], ["201"])
        page = Path(result["store_dir"], "index.html").read_text(encoding="utf-8")
        self.assertIn("LOAR story-world character mini", page)
        self.assertIn("Draft. Nothing has been posted.", page)
        self.assertIn("DM+Sans", page)
        self.assertIn("#1A1610", Path(result["store_dir"], "loar.css").read_text(encoding="utf-8"))
        self.assertNotIn("gmail.com", page)
        blockers = [item["label"] for item in result["checklist"]]
        self.assertIn("Posted to the platform", blockers)
        self.assertTrue(any("payout" in label.lower() for label in blockers))
        posted = next(item for item in result["checklist"] if item["id"] == "posted")
        self.assertFalse(posted["ready"])


class CommerceTests(unittest.TestCase):
    def setUp(self):
        from workshop.commerce import reset

        reset()

    def test_demo_checkout_discount_download_and_refund(self):
        from workshop.commerce import inventory_of, place_order, refund, resolve_download

        order = place_order(
            [{"variant_id": "mini-stl", "qty": 2}],
            {"name": "Ada Maker", "email": "ada@example.com"},
            "LOAR10",
            {"accepted": True, "charged": False, "provider": "demo"},
        )
        self.assertEqual(order["id"], "LOAR-1001")
        self.assertFalse(order["payment"]["charged"])
        self.assertEqual(order["total"], 14.4)
        self.assertEqual(inventory_of("mini-stl"), 18)
        self.assertTrue(order["draft"])
        token = order["downloads"][0]["path"].rsplit("/", 1)[-1]
        found = resolve_download(token)
        self.assertIsNotNone(found)
        self.assertIn(b"DRAFT", found[0].read_bytes())
        refunded = refund(order["id"])
        self.assertEqual(refunded["status"], "refunded")
        self.assertEqual(inventory_of("mini-stl"), 20)
        self.assertIsNone(resolve_download(token))

    def test_download_expires_and_stripe_stays_with_payments(self):
        from workshop.commerce import place_order, resolve_download
        from workshop.payments import verify_stripe_signature
        from workshop.secrets import Vault, child_env
        from workshop.shopfront import render_shop

        order = place_order(
            [{"variant_id": "asset-fbx", "qty": 1}],
            {"name": "Ada Maker", "email": "ada@example.com"},
            "",
            {"accepted": True, "charged": False, "provider": "demo"},
            ttl=-1,
        )
        token = order["downloads"][0]["path"].rsplit("/", 1)[-1]
        self.assertIsNone(resolve_download(token))
        page = render_shop()
        self.assertIn("LOAR story-world character mini", page)
        self.assertIn("Draft", page)
        self.assertNotIn("sk_test", page)
        secret = "wksec_stripe_hook_test_123456"
        payload = b'{"type":"checkout.session.completed"}'
        stamp = 1_700_000_000
        import hashlib
        import hmac

        signed = hmac.new(secret.encode(), f"{stamp}.".encode() + payload, hashlib.sha256).hexdigest()
        header = f"t={stamp},v1={signed}"
        self.assertTrue(verify_stripe_signature(payload, header, secret, now=stamp))
        self.assertFalse(verify_stripe_signature(payload, header, "wksec_other_hook_123456789", now=stamp))
        vault = Vault(
            {
                "STRIPE_SECRET_KEY": "wksec_stripe_key_1234567890",
                "STRIPE_WEBHOOK_SECRET": secret,
                "XAI_API_KEY": "wksec_model_should_not_reach_payments",
                "SHOPIFY_ADMIN_TOKEN": "wksec_shopify_should_stay_put_123",
            },
            "test",
        )
        env = child_env("payments", vault, {"WORKSHOP_MODE": "demo"})
        self.assertIn("STRIPE_SECRET_KEY", env)
        self.assertIn("STRIPE_WEBHOOK_SECRET", env)
        self.assertNotIn("XAI_API_KEY", env)
        self.assertNotIn("SHOPIFY_ADMIN_TOKEN", env)

    def test_http_checkout_does_not_charge(self):
        from workshop.commerce import reset
        from workshop.server import make_server, reset_desk

        reset()
        reset_desk()
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            body = json.dumps(
                {
                    "name": "Ada Maker",
                    "email": "ada@example.com",
                    "discount": "",
                    "lines": [{"variant_id": "prop-stl", "qty": 1}],
                }
            ).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/checkout",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request) as response:
                payload = json.load(response)
            self.assertFalse(payload["charged"])
            self.assertEqual(payload["order"]["status"], "fulfilled")
            self.assertNotIn("wksec_", json.dumps(payload))
            self.assertNotIn("ada@example.com", json.dumps(payload))
            forged = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/orders",
                headers={"x-cursor-identity": "not-a-signed-viewer"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(forged)
            self.assertEqual(caught.exception.code, 401)
            download = payload["order"]["downloads"][0]["path"]
            forged_download = urllib.request.Request(
                f"http://127.0.0.1:{port}{download}",
                headers={"x-cursor-identity": "not-a-signed-viewer"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(forged_download)
            self.assertEqual(caught.exception.code, 401)
            self.assertNotIn(b"ada@example.com", caught.exception.read())
            forged_order = urllib.request.Request(
                f"http://127.0.0.1:{port}/shop/order/{payload['order']['id']}",
                headers={"x-cursor-identity": "not-a-signed-viewer"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(forged_order)
            self.assertEqual(caught.exception.code, 401)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{download}") as response:
                self.assertIn(b"DRAFT", response.read())
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/shop/order/{payload['order']['id']}") as response:
                page = response.read()
            self.assertIn(payload["order"]["id"].encode(), page)
            self.assertNotIn(b"ada@example.com", page)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/orders") as response:
                orders = json.load(response)["orders"]
            self.assertEqual(orders[0]["id"], payload["order"]["id"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/brief") as response:
                brief = json.load(response)
            self.assertIn("does not charge", brief["summary"])
            self.assertFalse(brief["charged"])
        finally:
            server.shutdown()
            server.server_close()
            reset_desk()
            reset()


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ledger-")
        self.path = Path(self.tmp) / "ledger.db"
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_sample_totals_filters_and_dedupe(self):
        from workshop.ledger import ensure_sample, query, record, summary

        ensure_sample(self.path)
        first = summary(self.path)
        self.assertGreater(first["sales"], 0)
        self.assertGreater(first["fees"], 0)
        self.assertTrue(first["sample"])
        again = record(
            {
                "store_id": "gumroad",
                "type": "sale",
                "amount": 12,
                "currency": "USD",
                "fee": 1.2,
                "timestamp": "2026-12-03T19:22:00Z",
                "external_id": "fixture:gumroad:sale:1",
                "source": "fixture",
                "title": "duplicate",
            },
            self.path,
        )
        self.assertFalse(again)
        self.assertEqual(summary(self.path)["sales"], first["sales"])
        december_sales = query(self.path, store_id="ebay", kind="refund", since="2026-12-09", until="2026-12-09")
        self.assertEqual(len(december_sales), 1)
        self.assertEqual(december_sales[0]["amount"], 8)

    def test_email_csv_kofi_and_api_shape(self):
        from workshop.connectors import (
            EBAY_ORDERS,
            ETSY_RECEIPTS,
            FixtureMailbox,
            accept_kofi,
            api_request,
            import_csv,
            parse_mailbox,
            parse_sale_email,
        )
        from workshop.ledger import record_many, summary
        from workshop.secrets import Vault, child_env

        events = parse_mailbox(FixtureMailbox())
        stores = {event["store_id"] for event in events}
        self.assertIn("printables", stores)
        self.assertIn("unity", stores)
        self.assertIsNone(parse_sale_email({"id": "x", "subject": "Weekly printer tips", "body": "No sale", "date": "2026-12-01T00:00:00Z"}))
        record_many(events, self.path)
        record_many(events, self.path)
        self.assertEqual(summary(self.path)["events"], len(events))
        imported = import_csv(
            "store_id,type,amount,currency,fee,timestamp,external_id,title,status\n"
            "etsy,todo,,, ,2026-12-12T00:00:00Z,csv:etsy:todo:1,Finish payments,open\n"
        )
        self.assertEqual(imported[0]["source"], "csv")
        self.assertFalse(imported[0]["title"].startswith("="))
        token = "wksec_kofi_token_123456789"
        event = accept_kofi(
            json.dumps(
                {
                    "verification_token": token,
                    "type": "Donation",
                    "amount": "5.00",
                    "currency": "USD",
                    "timestamp": "2026-12-06T20:15:00Z",
                    "kofi_transaction_id": "txn-1",
                    "message": "hello",
                }
            ),
            token,
        )
        self.assertEqual(event["type"], "tip")
        self.assertNotIn("verification_token", event)
        self.assertIsNone(accept_kofi(json.dumps({"verification_token": "nope", "type": "Donation", "kofi_transaction_id": "txn-2", "timestamp": "2026-12-06T00:00:00Z"}), token))
        self.assertIsNone(api_request("etsy", {}))
        ready = api_request("etsy", {"ETSY_READONLY_ACCESS_TOKEN": "present", "ETSY_SHOP_ID": "123"})
        self.assertEqual(ready["url"], ETSY_RECEIPTS.format(shop_id="123"))
        self.assertNotIn("present", json.dumps(ready))
        self.assertEqual(api_request("ebay", {"EBAY_READONLY_ACCESS_TOKEN": "present"})["url"], EBAY_ORDERS)
        vault = Vault(
            {
                "XAI_API_KEY": "wksec_research_only_123456789",
                "ETSY_KEYSTRING": "wksec_etsy_keystring_1234567",
                "ETSY_ACCESS_TOKEN": "wksec_etsy_access_123456789",
                "GUMROAD_ACCESS_TOKEN": "wksec_gumroad_access_123456",
                "CULTS3D_API_KEY": "wksec_cults_api_key_12345678",
                "MYMINIFACTORY_ACCESS_TOKEN": "wksec_mmf_access_1234567890",
                "EBAY_CLIENT_ID": "wksec_ebay_client_id_1234567",
                "EBAY_CLIENT_SECRET": "wksec_ebay_client_secret_123",
                "KOFI_VERIFICATION_TOKEN": "wksec_kofi_token_123456789",
                "GMAIL_ACCESS_TOKEN": "wksec_gmail_read_1234567890",
                "PATREON_ACCESS_TOKEN": "wksec_patreon_access_123456",
                "STRIPE_SECRET_KEY": "wksec_stripe_not_for_tracker_1",
            },
            "test",
        )
        research = child_env("research", vault, {"WORKSHOP_MODE": "demo"})
        listings = child_env("listings", vault, {"WORKSHOP_MODE": "demo"})
        tracker = child_env("tracker", vault, {"WORKSHOP_MODE": "demo"})
        self.assertEqual(set(research) & set(vault.values), {"XAI_API_KEY"})
        self.assertIn("ETSY_KEYSTRING", listings)
        self.assertNotIn("GMAIL_ACCESS_TOKEN", listings)
        self.assertNotIn("XAI_API_KEY", listings)
        self.assertIn("GMAIL_ACCESS_TOKEN", tracker)
        self.assertIn("KOFI_VERIFICATION_TOKEN", tracker)
        self.assertNotIn("ETSY_KEYSTRING", tracker)
        self.assertNotIn("STRIPE_SECRET_KEY", tracker)


class WorkspaceTests(unittest.TestCase):
    def test_two_demo_owners_stay_separate_and_profit_is_not_revenue(self):
        from workshop.advisor import answer, approve, brief, draft_for
        from workshop.connectors import PLATFORMS
        from workshop.ledger import ensure_sample, listing_health, summary

        tmp = tempfile.mkdtemp(prefix="owners-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = Path(tmp) / "ledger.db"
        ensure_sample(path)
        from workshop.ledger import record

        loar = summary(path, workspace_id="loar")
        self.assertGreater(loar["sales"], 0)
        self.assertLess(loar["profit"], loar["sales"])
        self.assertGreater(loar["cogs"], 0)
        self.assertGreater(loar["ads"], 0)
        self.assertGreater(loar["refunds"], 0)
        self.assertGreater(loar["tax_set_aside"], 0)
        record(
            {
                "workspace_id": "other",
                "store_id": "other-shop",
                "type": "sale",
                "amount": 500,
                "currency": "USD",
                "fee": 0,
                "timestamp": "2026-12-11T00:00:00Z",
                "external_id": "fixture:other:sale:1",
                "source": "fixture",
                "title": "Other owner",
            },
            path,
        )
        self.assertEqual(summary(path, workspace_id="loar")["sales"], loar["sales"])
        health = listing_health(path, "loar")
        problems = {item["title"]: item["problems"] for item in health}
        self.assertIn("missing tags", problems["LOAR character mini"])
        self.assertIn("low stock", problems["LOAR story-world prop"])
        self.assertIn("missing photo", problems["LOAR story-world game asset"])
        self.assertIn("missing price", problems["LOAR story-world game asset"])
        note = brief(path, "loar")
        self.assertIn("LOAR", note["headline"])
        self.assertTrue(note["anomalies"])
        reply = answer("what is profit?", path, "loar")
        self.assertIn(f"{loar['profit']:.2f}", reply["answer"])
        self.assertFalse(reply["posted"])
        draft = draft_for("loar", "reply", path)
        self.assertEqual(draft["status"], "draft")
        self.assertFalse(draft["posted"])
        approved = approve(draft["id"], path)
        self.assertEqual(approved["status"], "approved")
        self.assertFalse(approved["posted"])
        by_source = {item["id"]: item["source"] for item in PLATFORMS}
        self.assertEqual(by_source["shopify"], "api")
        self.assertEqual(by_source["amazon"], "api")
        self.assertEqual(by_source["printables"], "email")
        self.assertEqual(by_source["kofi"], "webhook")
        self.assertEqual(by_source["meta-ads"], "manual")
        self.assertEqual(by_source["cgtrader"], "email")


if __name__ == "__main__":
    unittest.main()
