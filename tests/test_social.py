"""Social board, tracked links, content drafts, and the approval gate."""

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from workshop.advisor import brief
from workshop.ledger import ensure_sample, query, summary
from workshop.secrets import Vault, child_env
from workshop.social import (
    build_tracked_link,
    click_authorized,
    click_signature,
    draft_post,
    draft_video_metadata,
    lookup_link,
    record_click,
    reset_clicks,
    social_request,
    top_content,
    track_click,
)


class SocialTests(unittest.TestCase):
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

    def test_a_video_drives_a_shop_sale(self):
        ensure_sample(self.path)
        totals = summary(self.path, workspace_id="loar")
        youtube = next(row for row in totals["by_channel"] if row["channel"] == "youtube")
        self.assertEqual(youtube["sales"], 8)
        content = next(row for row in totals["by_content"] if row["content_id"] == "yt:cinematic-mini-tour")
        self.assertEqual(content["sales"], 8)
        self.assertEqual(content["clicks"], 14)
        ranked = top_content(self.path)["content"][0]
        self.assertEqual(ranked["title"], "Cinematic mini tour")
        self.assertEqual(ranked["sales"], 8)
        note = brief(self.path)
        self.assertIn("Cinematic mini tour", note["summary"])
        self.assertIn("drove $8.00", note["drove_sales"])
        self.assertIn("prop turntable", note["next_post"])

    def test_tracked_link_stays_on_the_shop_and_drafts_are_not_posted(self):
        link = build_tracked_link("youtube", "mini", "yt:cinematic-mini-tour", path=self.path)
        self.assertFalse(link["posted"])
        self.assertTrue(link["target"].startswith("/shop?"))
        self.assertIn("utm_source=youtube", link["target"])
        self.assertEqual(link["path"], "/r/" + link["code"])
        followed = record_click(link["code"], self.path)
        self.assertEqual(followed["target"], link["target"])
        self.assertIsNone(record_click("not-a-real-link", self.path))
        self.assertFalse(any(row["external_id"].startswith("click:not-a-real-link") for row in query(self.path)))
        self.assertIsNone(lookup_link("https://evil.example", self.path))
        with self.assertRaises(Exception):
            build_tracked_link("youtube", "mini", destination="https://evil.example", path=self.path)
        post = draft_post("x-loar", "mini", self.path)
        self.assertFalse(post["posted"])
        self.assertIn("not posted", post["body"])
        video = draft_video_metadata("mini", self.path)
        self.assertFalse(video["posted"])
        self.assertIn("Shorts", video["shorts_script"])
        self.assertFalse(video["plan_draft"]["posted"])
        self.assertTrue(video["weekly_plan"])

    def test_repeat_clicks_are_deduped_and_then_rate_limited(self):
        reset_clicks()
        link = build_tracked_link("youtube", "mini", "yt:cinematic-mini-tour", path=self.path)
        first = track_click(link["code"], "198.51.100.10", path=self.path, now=1000)
        second = track_click(link["code"], "198.51.100.10", path=self.path, now=1010)
        later = track_click(link["code"], "198.51.100.10", path=self.path, now=1040)
        self.assertEqual(first["status"], "counted")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(later["status"], "counted")
        clicks = [row for row in query(self.path) if row["type"] == "click" and link["code"] in row["external_id"]]
        self.assertEqual(len(clicks), 2)
        for index in range(30):
            missed = track_click("missing-link-code", "198.51.100.20", path=self.path, now=2000 + index)
            self.assertEqual(missed["status"], "missing")
        blocked = track_click(link["code"], "198.51.100.20", path=self.path, now=2031)
        self.assertEqual(blocked["status"], "limited")
        self.assertFalse(any(row["external_id"].startswith("click:missing-link-code") for row in query(self.path)))
        other = track_click(link["code"], "198.51.100.21", path=self.path, now=2031)
        self.assertEqual(other["status"], "counted")

    def test_http_unknown_links_do_not_count_and_repeats_are_limited(self):
        from workshop.server import make_server

        reset_clicks()
        link = build_tracked_link("youtube", "mini", path=self.path)
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            import http.client

            unknown = urllib.request.Request(f"http://127.0.0.1:{port}/r/not-a-real-link")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(unknown)
            self.assertEqual(caught.exception.code, 404)
            self.assertFalse(any(row["external_id"].startswith("click:not-a-real-link") for row in query(self.path)))
            connection = http.client.HTTPConnection("127.0.0.1", port)
            connection.request("GET", f"/r/{link['code']}")
            followed = connection.getresponse()
            self.assertEqual(followed.status, 302)
            self.assertIn("/shop", followed.getheader("Location") or "")
            followed.read()
            address = "198.51.100.77"
            for _ in range(30):
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/r/not-a-real-link",
                    headers={"X-Forwarded-For": address},
                )
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request)
                self.assertEqual(caught.exception.code, 404)
            blocked = urllib.request.Request(
                f"http://127.0.0.1:{port}/r/{link['code']}",
                headers={"X-Forwarded-For": address},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(blocked)
            self.assertEqual(caught.exception.code, 429)
        finally:
            server.shutdown()
            server.server_close()
            reset_clicks()

    def test_anonymous_click_redirects_without_a_ledger_row(self):
        import http.client

        from workshop.server import make_server

        previous_app = os.environ.get("CURSOR_APP_ID")
        previous_token = os.environ.get("STORE_CHIEF_MCP_TOKEN")
        os.environ["CURSOR_APP_ID"] = "app_test_store_chief"
        os.environ["STORE_CHIEF_MCP_TOKEN"] = "mcp-test-token-value-0123456789abcdef"
        from workshop.identity_gate import reset_for_tests as reset_identity

        reset_identity()
        reset_clicks()
        link = build_tracked_link("youtube", "mini", path=self.path)
        self.assertIn("t=", link["path"])
        self.assertTrue(click_authorized(link["code"], click_signature(link["code"])))
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            before = [row for row in query(self.path) if row["type"] == "click" and link["code"] in row["external_id"]]
            connection = http.client.HTTPConnection("127.0.0.1", port)
            connection.request("GET", f"/r/{link['code']}")
            bare = connection.getresponse()
            self.assertEqual(bare.status, 302)
            bare.read()
            after = [row for row in query(self.path) if row["type"] == "click" and link["code"] in row["external_id"]]
            self.assertEqual(len(after), len(before))
            connection.request("GET", link["path"])
            signed = connection.getresponse()
            self.assertEqual(signed.status, 302)
            signed.read()
            counted = [row for row in query(self.path) if row["type"] == "click" and link["code"] in row["external_id"]]
            self.assertEqual(len(counted), len(before) + 1)
        finally:
            server.shutdown()
            server.server_close()
            if previous_app is None:
                os.environ.pop("CURSOR_APP_ID", None)
            else:
                os.environ["CURSOR_APP_ID"] = previous_app
            if previous_token is None:
                os.environ.pop("STORE_CHIEF_MCP_TOKEN", None)
            else:
                os.environ["STORE_CHIEF_MCP_TOKEN"] = previous_token
            reset_identity()
            reset_clicks()

    def test_social_request_names_the_scheme_and_hides_the_token(self):
        token = "wksec_youtube_oauth_should_not_leak"
        ready = social_request("youtube", {"YOUTUBE_OAUTH_TOKEN": token})
        self.assertEqual(ready["auth"], "bearer")
        self.assertIn("youtubeanalytics.googleapis.com", ready["url"])
        self.assertNotIn(token, json.dumps(ready))
        self.assertIsNone(social_request("youtube", {}))
        discord = social_request("discord", {"DISCORD_BOT_TOKEN": token})
        self.assertEqual(discord["auth"], "bot")
        self.assertNotIn(token, json.dumps(discord))
        vault = Vault(
            {
                "YOUTUBE_API_KEY": "wksec_youtube_api_key_1234567",
                "YOUTUBE_OAUTH_TOKEN": token,
                "X_BEARER_TOKEN": "wksec_x_bearer_token_12345678",
                "TIKTOK_ACCESS_TOKEN": "wksec_tiktok_access_12345678",
                "META_ACCESS_TOKEN": "wksec_meta_access_token_12345",
                "PINTEREST_ACCESS_TOKEN": "wksec_pinterest_access_123456",
                "DISCORD_BOT_TOKEN": "wksec_discord_bot_token_12345",
                "XAI_API_KEY": "wksec_model_key_should_not_spread",
            },
            "test",
        )
        chief = child_env("chief", vault, {"WORKSHOP_MODE": "demo"})
        social = child_env("social", vault, {"WORKSHOP_MODE": "demo"})
        content = child_env("content", vault, {"WORKSHOP_MODE": "demo"})
        for name in vault.values:
            self.assertNotIn(name, chief)
        self.assertEqual(set(social) & set(vault.values), set(vault.values) - {"XAI_API_KEY"})
        self.assertEqual(set(content) & set(vault.values), set(social) & set(vault.values))
        self.assertNotIn("XAI_API_KEY", social)
