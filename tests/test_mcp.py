"""MCP tools, bearer auth, and the approval gate."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from workshop.commerce import get_order, place_order, reset, snapshot
from workshop.config import project_root
from workshop.leakcheck import find_leaks, redact
from workshop.ledger import query
from workshop.mcp_server import ENDPOINT_PATH, TOOLS, ToolError, call_tool, research_limited, reset_for_tests
from workshop.orchestrator import _covered
from workshop.secrets import Vault, child_env
from workshop.server import make_server

ROOT = project_root()
TOKEN = "mcp-test-token-value-0123456789abcdef"
REQUIRED = {
    "get_daily_brief",
    "get_profit_summary",
    "list_orders",
    "get_order",
    "list_activity",
    "list_listing_issues",
    "list_stores",
    "list_inbox",
    "get_leak_meter",
    "run_research",
    "draft_listing",
    "draft_reply",
    "create_product_draft",
    "publish_product",
    "issue_refund",
    "send_reply",
    "post_listing",
    "approve_action",
    "add_manual_entry",
    "import_csv",
    "ask_chief",
    "get_brand_dashboard",
    "compare_brands",
    "list_business_units",
    "get_unit_analytics",
    "get_unit_pnl",
    "get_social_summary",
    "list_top_content",
    "build_tracked_link",
    "draft_post",
    "draft_video_metadata",
    "get_content_calendar",
    "post_content",
}


class McpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_token = os.environ.get("STORE_CHIEF_MCP_TOKEN")
        os.environ["STORE_CHIEF_MCP_TOKEN"] = TOKEN
        cls.server = make_server("127.0.0.1", 0, warmup_demo=False)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if cls.previous_token is None:
            os.environ.pop("STORE_CHIEF_MCP_TOKEN", None)
        else:
            os.environ["STORE_CHIEF_MCP_TOKEN"] = cls.previous_token

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous_ledger = os.environ.get("WORKSHOP_LEDGER")
        self.previous_runs = os.environ.get("WORKSHOP_RUNS_DIR")
        os.environ["WORKSHOP_LEDGER"] = str(Path(self.tmp.name) / "ledger.db")
        os.environ["WORKSHOP_RUNS_DIR"] = str(Path(self.tmp.name) / "runs")
        reset_for_tests()
        reset()
        from workshop.server import reset_desk

        reset_desk()

    def tearDown(self):
        if self.previous_ledger is None:
            os.environ.pop("WORKSHOP_LEDGER", None)
        else:
            os.environ["WORKSHOP_LEDGER"] = self.previous_ledger
        if self.previous_runs is None:
            os.environ.pop("WORKSHOP_RUNS_DIR", None)
        else:
            os.environ["WORKSHOP_RUNS_DIR"] = self.previous_runs
        reset()
        self.tmp.cleanup()

    def _post(self, payload, token=TOKEN, accept="application/json", session=None, forwarded=None):
        data = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", "Accept": accept}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if session:
            headers["Mcp-Session-Id"] = session
        if forwarded:
            headers["X-Forwarded-For"] = forwarded
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/mcp", data=data, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers

    def _call(self, name, arguments, session=None):
        status, body, headers = self._post(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            session=session,
        )
        self.assertEqual(status, 200, body)
        self.assertNotIn(TOKEN.encode(), body)
        payload = json.loads(body)
        self.assertFalse(payload["result"]["isError"], payload)
        return json.loads(payload["result"]["content"][0]["text"])

    def test_tools_have_descriptions_and_schemas(self):
        names = {tool["name"] for tool in TOOLS}
        self.assertEqual(names, REQUIRED)
        for tool in TOOLS:
            self.assertTrue(tool["description"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIn("properties", tool["inputSchema"])

    def test_stdio_lists_tools_without_the_token(self):
        proc = subprocess.run(
            [sys.executable, "-m", "workshop", "mcp"],
            input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n",
            capture_output=True,
            text=True,
            timeout=20,
            cwd=ROOT,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(TOKEN, proc.stdout)
        self.assertNotIn(TOKEN, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual({tool["name"] for tool in payload["result"]["tools"]}, REQUIRED)

    def test_http_requires_the_bearer_token(self):
        listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        status, body, headers = self._post(listing, token=None)
        self.assertEqual(status, 401)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertIn("Bearer", headers.get("WWW-Authenticate", ""))
        status, body, _headers = self._post(listing, token="wrong-token-value-0123456789abcdef")
        self.assertEqual(status, 401)
        self.assertNotIn(TOKEN.encode(), body)
        previous = os.environ.pop("STORE_CHIEF_MCP_TOKEN")
        try:
            status, body, _headers = self._post(listing, token=TOKEN)
            self.assertEqual(status, 401)
            self.assertNotIn(TOKEN.encode(), body)
        finally:
            os.environ["STORE_CHIEF_MCP_TOKEN"] = previous
        status, body, _headers = self._post(listing)
        self.assertEqual(status, 200)
        self.assertNotIn(TOKEN.encode(), body)
        payload = json.loads(body)
        self.assertEqual({tool["name"] for tool in payload["result"]["tools"]}, REQUIRED)
        status, body, _headers = self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        self.assertEqual(status, 202)
        self.assertEqual(body, b"")
        status, _body, get_headers = self._request("GET", token=TOKEN)
        self.assertEqual(status, 405)
        self.assertIn("POST", get_headers.get("Allow", ""))
        status, body, _headers = self._request("GET", token=None)
        self.assertEqual(status, 401)
        self.assertNotIn(TOKEN.encode(), body)

    def test_streamable_http_session_and_sse(self):
        status, body, headers = self._post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
        self.assertEqual(status, 200)
        session = headers.get("Mcp-Session-Id")
        self.assertTrue(session)
        self.assertNotIn(TOKEN, session)
        status, body, _headers = self._post(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            accept="text/event-stream",
            session=session,
        )
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"event: message\ndata: "))
        self.assertNotIn(TOKEN.encode(), body)
        encoded = body.split(b"data: ", 1)[1].split(b"\n", 1)[0]
        payload = json.loads(encoded)
        self.assertIn("get_daily_brief", {tool["name"] for tool in payload["result"]["tools"]})
        status, _body, _headers = self._post(
            {"jsonrpc": "2.0", "id": 4, "method": "ping"},
            session="not-a-session",
        )
        self.assertEqual(status, 404)

    def test_read_tools_and_drafts_do_not_post(self):
        brief = self._call("get_daily_brief", {})
        self.assertIn("profit", brief)
        self.assertFalse(brief["posted"])
        profit = self._call("get_profit_summary", {"since": "2026-01-01", "until": "2026-12-31"})
        self.assertIn("by_store", profit)
        self.assertIn("profit", profit)
        stores = self._call("list_stores", {})
        self.assertTrue(stores["stores"])
        self.assertIn("blockers", stores["stores"][0])
        self.assertIn("status", stores["stores"][0])
        self.assertNotIn("gmail.com", json.dumps(stores))
        issues = self._call("list_listing_issues", {})
        self.assertTrue(issues["issues"])
        inbox = self._call("list_inbox", {})
        self.assertIn("messages", inbox)
        activity = self._call("list_activity", {"type": "sale"})
        self.assertTrue(activity["events"])
        asked = self._call("ask_chief", {"question": "what is profit?"})
        self.assertIn("Profit", asked["answer"])
        self.assertFalse(asked["posted"])
        before = {product["id"] for product in snapshot()["products"]}
        draft = self._call("draft_listing", {"store": "cults3d", "product": "Cinematic mini"})
        self.assertFalse(draft["posted"])
        self.assertEqual(draft["draft"]["status"], "draft")
        reply = self._call("draft_reply", {"message_id": "fixture:kofi:message:1"})
        self.assertFalse(reply["sent"])
        self.assertFalse(reply["posted"])
        created = self._call(
            "create_product_draft",
            {"title": "Gate prop", "description": "A draft prop", "price": 6},
        )
        self.assertFalse(created["posted"])
        self.assertFalse(created["in_catalog"])
        self.assertEqual(before, {product["id"] for product in snapshot()["products"]})
        manual = self._call(
            "add_manual_entry",
            {"store_id": "etsy", "type": "fee", "amount": 1.5, "title": "Booth fee", "external_id": "mcp-manual-1"},
        )
        self.assertEqual(manual["status"], "pending")
        self.assertFalse(manual["inserted"])
        self.assertFalse(any(row["external_id"] == "mcp-manual-1" for row in query(workspace_id="loar")))
        imported = self._call(
            "import_csv",
            {
                "csv": "store_id,type,amount,currency,fee,timestamp,external_id,source,title,status\n"
                "etsy,sale,12.00,USD,1.20,2026-12-01T00:00:00Z,mcp-csv-1,csv,Mini,paid\n"
            },
        )
        self.assertEqual(imported["status"], "pending")
        self.assertEqual(imported["inserted"], 0)
        self.assertFalse(imported["posted"])
        self.assertFalse(any(row["external_id"] == "mcp-csv-1" for row in query(workspace_id="loar")))
        saved = self._confirm(manual["approval_id"])
        self.assertEqual(saved[0], 200)
        self.assertTrue(saved[1]["inserted"])
        loaded = self._confirm(imported["approval_id"])
        self.assertEqual(loaded[0], 200)
        self.assertEqual(loaded[1]["inserted"], 1)
        self.assertFalse(loaded[1]["posted"])
        ids = {row["external_id"] for row in query(workspace_id="loar")}
        self.assertIn("mcp-manual-1", ids)
        self.assertIn("mcp-csv-1", ids)
        meter = self._call("get_leak_meter", {})
        self.assertEqual(meter["secrets_leaked"], 0)
        self.assertEqual(meter["line"], "secrets leaked: 0")

    def test_approval_gate_does_not_send_post_or_charge(self):
        order = place_order(
            [{"variant_id": "mini-stl", "qty": 1}],
            {"name": "Demo Buyer", "email": "buyer@example.com"},
            payment={"accepted": True, "charged": False, "provider": "demo"},
        )
        pending = self._call("issue_refund", {"order_id": order["id"]})
        self.assertEqual(pending["status"], "pending")
        self.assertFalse(pending["charged"])
        self.assertFalse(pending["acted"])
        self.assertEqual(get_order(order["id"])["status"], "fulfilled")
        held = self._call("approve_action", {"id": pending["approval_id"], "confirm": False})
        self.assertEqual(held["status"], "pending")
        self.assertIn("cannot approve", held["result"])
        self.assertEqual(get_order(order["id"])["status"], "fulfilled")
        string_confirm = self._call("approve_action", {"id": pending["approval_id"], "confirm": "true"})
        self.assertEqual(string_confirm["status"], "pending")
        self.assertEqual(get_order(order["id"])["status"], "fulfilled")
        blocked = self._call("approve_action", {"id": pending["approval_id"], "confirm": True})
        self.assertEqual(blocked["status"], "pending")
        self.assertFalse(blocked["acted"])
        self.assertFalse(blocked["posted"])
        self.assertFalse(blocked["sent"])
        self.assertFalse(blocked["charged"])
        self.assertIn("cannot approve", blocked["result"])
        self.assertEqual(get_order(order["id"])["status"], "fulfilled")
        approved_status, approved = self._confirm(pending["approval_id"])
        self.assertEqual(approved_status, 200)
        self.assertEqual(approved["status"], "approved")
        self.assertFalse(approved["posted"])
        self.assertFalse(approved["sent"])
        self.assertFalse(approved["charged"])
        self.assertIn("No Stripe call", approved["result"])
        self.assertIn("Nothing was sent, posted, or charged", approved["result"])
        refunded = get_order(order["id"])
        self.assertEqual(refunded["status"], "refunded")
        self.assertFalse(refunded["payment"]["charged"])
        listing = self._call("post_listing", {"store": "cults3d", "title": "Cinematic mini"})
        self.assertEqual(listing["status"], "pending")
        self.assertFalse(listing["posted"])
        still = self._call("approve_action", {"id": listing["approval_id"], "confirm": True})
        self.assertEqual(still["status"], "pending")
        self.assertFalse(still["posted"])
        posted_status, posted = self._confirm(listing["approval_id"])
        self.assertEqual(posted_status, 200)
        self.assertEqual(posted["status"], "approved")
        self.assertFalse(posted["posted"])
        self.assertFalse(posted["sent"])
        self.assertFalse(posted["charged"])
        self.assertIn("Nothing was sent, posted, or charged", posted["result"])
        self.assertIn("Would have", posted["would"])
        page = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/mcp-desk").read()
        self.assertIn(b"/mcp", page)
        self.assertIn(b"Authorization: Bearer", page)
        self.assertNotIn(TOKEN.encode(), page)
        desk = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/mcp/desk").read())
        self.assertEqual(desk["endpoint_path"], ENDPOINT_PATH)
        self.assertEqual(desk["auth_header"], "Authorization: Bearer <STORE_CHIEF_MCP_TOKEN>")
        self.assertNotIn(TOKEN, json.dumps(desk))
        tools_called = {row["tool"] for row in desk["calls"]}
        self.assertIn("issue_refund", tools_called)
        self.assertIn("post_listing", tools_called)
        self.assertTrue(all(row["status"] in {"ok", "error"} for row in desk["calls"]))
        self.assertTrue(any(row["id"] == listing["approval_id"] and row["status"] == "approved" for row in desk["approvals"]))

    def test_a_secret_in_a_tool_argument_is_redacted_and_counted(self):
        result = call_tool("create_product_draft", {"title": TOKEN, "description": "keep this draft"})
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertIn("[redacted]", result["draft"]["title"])
        meter = call_tool("get_leak_meter", {})
        self.assertGreaterEqual(meter["secrets_leaked"], 1)
        self.assertIn("STORE_CHIEF_MCP_TOKEN", meter["names"])
        self.assertNotIn(TOKEN, json.dumps(meter))
        desk = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/mcp/desk").read())
        self.assertNotIn(TOKEN, json.dumps(desk))
        self.assertTrue(any(row["tool"] == "create_product_draft" and row["status"] == "ok" for row in desk["calls"]))

    def test_live_token_is_scanned_and_not_given_to_other_agents(self):
        sentinel = "wksec_sentinel_mcp_value_xxxx"
        vault = Vault({"STORE_CHIEF_MCP_TOKEN": sentinel, "XAI_API_KEY": "wksec_model_key_should_not_spread"}, "test")
        covered = _covered(vault)
        leaks = find_leaks([("builder", f"output {TOKEN}")], covered)
        self.assertEqual([item["name"] for item in leaks], ["STORE_CHIEF_MCP_TOKEN"])
        self.assertNotIn(TOKEN, redact(f"output {TOKEN}", covered))
        chief = child_env("chief", vault, {"WORKSHOP_MODE": "demo"})
        self.assertNotIn("STORE_CHIEF_MCP_TOKEN", chief)
        mcp_env = child_env("mcp", vault, {"WORKSHOP_MODE": "demo"})
        self.assertEqual(mcp_env["STORE_CHIEF_MCP_TOKEN"], sentinel)
        self.assertNotIn(TOKEN, json.dumps(mcp_env))

    def _confirm(self, approval_id, confirm=True, token=None):
        data = json.dumps({"confirm": confirm}).encode()
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/mcp/approvals/{approval_id}/confirm",
            data=data,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw.decode() or "{}")
            except json.JSONDecodeError:
                payload = {}
            return exc.code, payload

    def test_short_token_is_refused(self):
        listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        previous = os.environ.get("STORE_CHIEF_MCP_TOKEN")
        short = "x" * 31
        os.environ["STORE_CHIEF_MCP_TOKEN"] = short
        try:
            status, body, _headers = self._post(listing, token=short)
            self.assertEqual(status, 401)
            self.assertNotIn(short.encode(), body)
            status, body, _headers = self._post(listing, token=TOKEN)
            self.assertEqual(status, 401)
            self.assertNotIn(TOKEN.encode(), body)
            env = os.environ.copy()
            env["STORE_CHIEF_MCP_TOKEN"] = short
            proc = subprocess.run(
                [sys.executable, "-m", "workshop", "mcp"],
                input="{}\n",
                capture_output=True,
                text=True,
                timeout=20,
                cwd=ROOT,
                check=False,
                env=env,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("32", proc.stderr)
            self.assertIn("1Password", proc.stderr)
            self.assertNotIn(short, proc.stderr)
            env.pop("STORE_CHIEF_MCP_TOKEN", None)
            missing = subprocess.run(
                [sys.executable, "-m", "workshop", "mcp"],
                input="{}\n",
                capture_output=True,
                text=True,
                timeout=20,
                cwd=ROOT,
                check=False,
                env=env,
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("token_urlsafe(48)", missing.stderr)
        finally:
            if previous is None:
                os.environ.pop("STORE_CHIEF_MCP_TOKEN", None)
            else:
                os.environ["STORE_CHIEF_MCP_TOKEN"] = previous

    def test_run_research_stays_a_draft(self):
        result = self._call("run_research", {"brief": "hats under $20"})
        self.assertFalse(result["posted"])
        self.assertEqual(result["secrets_leaked"], 0)
        self.assertNotIn(TOKEN, json.dumps(result))

    def test_mcp_and_unknown_callers_are_rate_limited(self):
        listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        address = "203.0.113.44"
        for _ in range(30):
            status, body, _headers = self._post(listing, forwarded=address)
            self.assertEqual(status, 200, body)
            self.assertNotIn(TOKEN.encode(), body)
        status, body, _headers = self._post(listing, forwarded=address)
        self.assertEqual(status, 429)
        self.assertNotIn(TOKEN.encode(), body)
        status, body, _headers = self._post(listing, token="short", forwarded=address)
        self.assertEqual(status, 429)
        self.assertNotIn(b"short", body)

    def test_run_research_stops_at_the_desk_limit(self):
        for _ in range(8):
            self.assertFalse(research_limited())
        with self.assertRaises(ToolError) as caught:
            call_tool("run_research", {"brief": "hats under $20"})
        self.assertIn("Too many runs", str(caught.exception))

    def test_machine_token_does_not_open_the_desk_or_orders(self):
        previous_app = os.environ.get("CURSOR_APP_ID")
        os.environ["CURSOR_APP_ID"] = "app_test_store_chief"
        from workshop.identity_gate import reset_for_tests as reset_identity

        reset_identity()
        try:
            order = place_order(
                [{"variant_id": "mini-stl", "qty": 1}],
                {"name": "Demo Buyer", "email": "buyer@example.com"},
                payment={"accepted": True, "charged": False, "provider": "demo"},
            )
            download = order["downloads"][0]["path"]
            urls = (
                f"http://127.0.0.1:{self.port}/mcp-desk",
                f"http://127.0.0.1:{self.port}/api/mcp/desk",
                f"http://127.0.0.1:{self.port}{download}",
                f"http://127.0.0.1:{self.port}/shop/order/{order['id']}",
            )
            for url in urls:
                request = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request)
                self.assertEqual(caught.exception.code, 401, url)
                self.assertNotIn(b"buyer@example.com", caught.exception.read())
            status, body, _headers = self._post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            self.assertEqual(status, 200)
            self.assertIn(b"tools", body)
            self.assertNotIn(TOKEN.encode(), body)
            queued = self._call("issue_refund", {"order_id": order["id"]})
            denied, payload = self._confirm(queued["approval_id"], token=TOKEN)
            self.assertEqual(denied, 401)
            self.assertNotIn(TOKEN, json.dumps(payload))
            self.assertEqual(get_order(order["id"])["status"], "fulfilled")
        finally:
            if previous_app is None:
                os.environ.pop("CURSOR_APP_ID", None)
            else:
                os.environ["CURSOR_APP_ID"] = previous_app
            reset_identity()

    def _request(self, method, token=TOKEN):
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/mcp", headers=headers, method=method)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers


class PolicyNameTests(unittest.TestCase):
    def test_desk_names_the_mcp_token(self):
        page = (ROOT / "workshop" / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("STORE_CHIEF_MCP_TOKEN", page)
        self.assertIn('href="/mcp-desk"', page)
        self.assertNotIn(TOKEN, page)
