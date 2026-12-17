"""Ensure the portable, public replay matches the SQLite fixture and reports."""
import base64
import hashlib
import unittest

from fastapi.testclient import TestClient

from build_replay import render
from identity import credentials
from lab import ROOT
from server import create_app


class ReplayTests(unittest.TestCase):
    def test_recorded_frames_and_numbers(self):
        html = (ROOT / "replay.html").read_text("utf-8")
        self.assertEqual(render(html), html)
        self.assertNotIn("<script", html)
        self.assertEqual(html.count("SEC-07 / temporary"), 2)
        self.assertEqual(html.count("GEN-01 / role:staff"), 4)

    def test_console_assets_and_replay_policy(self):
        with TestClient(create_app(credentials())) as client:
            for path in ("/", "/static/app.css", "/static/app.js"):
                r = client.get(path)
                self.assertEqual(r.status_code, 200)
                self.assertIn("default-src 'self'", r.headers["content-security-policy"])
            replay = client.get("/replay")
            css = replay.text.replace("\r\n", "\n").split("<style>")[1].split("</style>")[0]
            digest = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode()
            self.assertIn(f"'sha256-{digest}'", replay.headers["content-security-policy"])
            self.assertEqual(client.get("/static/fixtures.sql").status_code, 404)
