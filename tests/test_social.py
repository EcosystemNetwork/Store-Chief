"""Social board, tracked links, content drafts, and the approval gate."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from workshop.advisor import brief
from workshop.ledger import ensure_sample, summary
from workshop.secrets import Vault, child_env
from workshop.social import (
    build_tracked_link,
    draft_post,
    draft_video_metadata,
    lookup_link,
    record_click,
    social_request,
    top_content,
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
