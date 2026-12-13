"""Admin sign-in. These tests never include the password."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request

from workshop.admin_auth import credentials_match, issue_session, session_ok
from workshop.server import make_server


class AdminAuthTest(unittest.TestCase):
    def test_wrong_secret_is_rejected(self):
        self.assertFalse(credentials_match("ericnans@gmail.com", "not-the-admin-secret"))
        self.assertFalse(credentials_match("someone-else@example.com", "not-the-admin-secret"))
        self.assertFalse(credentials_match("", ""))
        self.assertFalse(credentials_match(None, None))

    def test_session_cookie_expires(self):
        token = issue_session(now=1_700_000_000)
        header = f"store_chief_admin={token}"
        self.assertTrue(session_ok(header, now=1_700_000_000))
        self.assertFalse(session_ok(header, now=1_700_000_000 + 13 * 60 * 60))
        self.assertFalse(session_ok("store_chief_admin=v1.1.not-a-signature", now=1))
        self.assertFalse(session_ok("", now=1))

    def test_desk_stays_behind_the_admin_session(self):
        server = make_server("127.0.0.1", 0, warmup_demo=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode("utf-8")
            self.assertIn("Sign in", page)
            self.assertIn('type="password"', page)
            self.assertNotIn("Grok Build sign-in", page)
            attempt = "not-the-admin-secret"
            body = json.dumps({"email": "ericnans@gmail.com", "password": attempt}).encode()
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/login",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            payload = caught.exception.read()
            self.assertEqual(caught.exception.code, 401)
            self.assertNotIn(attempt.encode(), payload)
            with self.assertRaises(urllib.error.HTTPError) as blocked:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview")
            self.assertEqual(blocked.exception.code, 401)
            cookie = f"store_chief_admin={issue_session()}"
            overview = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/overview",
                headers={"Cookie": cookie},
            )
            with urllib.request.urlopen(overview) as response:
                data = json.load(response)
            self.assertEqual(response.status, 200)
            self.assertGreaterEqual(len(data["social"]["accounts"]), 24)
            self.assertGreaterEqual(len(data["connections"]), 15)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
