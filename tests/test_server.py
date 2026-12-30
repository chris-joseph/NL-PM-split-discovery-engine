"""Checks on what the server refuses when it is reachable from outside."""

import base64
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import engine_app
from src.engine import build


class Quiet(engine_app.Handler):
    def log_message(self, *args: object) -> None:
        pass


class TestGuards(unittest.TestCase):
    def setUp(self) -> None:
        env = mock.patch.dict(os.environ, {"APP_HOSTS": "discovery.example", "APP_AUTH_USER": "u",
                                           "APP_AUTH_PASS": "p", "ASK_PER_HOUR": "1"})
        env.start()
        self.addCleanup(env.stop)
        engine_app._asked.clear()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def status(self, path: str, host: str = "discovery.example", login: str = "u:p", body: bytes | None = None) -> int:
        headers = {"Host": host, "Content-Type": "application/json"}
        if login:
            headers["Authorization"] = "Basic " + base64.b64encode(login.encode()).decode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, body, headers), timeout=5) as reply:
                return reply.status
        except urllib.error.HTTPError as error:
            error.close()
            return error.code

    def test_password_and_host_name_are_required(self) -> None:
        self.assertEqual(self.status("/nothing"), 404)
        self.assertEqual(self.status("/nothing", login=""), 401)
        self.assertEqual(self.status("/nothing", login="u:wrong"), 401)
        self.assertEqual(self.status("/nothing", host="elsewhere.example"), 403)
        self.assertEqual(self.status("/api/ask", login="", body=b'{"question":"x"}'), 401)

    def test_served_dashboard_shows_the_other_pages(self) -> None:
        template = build.TEMPLATE.read_bytes()
        self.assertIn(engine_app.HIDDEN_NAV, template)
        with tempfile.TemporaryDirectory() as folder:
            dashboard = Path(folder) / "dashboard.html"
            dashboard.write_bytes(template)
            with mock.patch.object(engine_app, "DASHBOARD", dashboard):
                request = urllib.request.Request(self.base + "/", headers={
                    "Host": "discovery.example", "Authorization": "Basic " + base64.b64encode(b"u:p").decode()})
                with urllib.request.urlopen(request, timeout=5) as reply:
                    served = reply.read()
        self.assertIn(engine_app.SHOWN_NAV, served)
        self.assertNotIn(engine_app.HIDDEN_NAV, served)

    def test_head_gives_headers_without_a_body(self) -> None:
        request = urllib.request.Request(self.base + "/api/health", method="HEAD")
        with urllib.request.urlopen(request, timeout=5) as reply:
            self.assertEqual((reply.status, reply.read()), (200, b""))
            self.assertNotEqual(reply.headers["Content-Length"], "0")

    def test_health_check_is_open(self) -> None:
        self.assertEqual(self.status("/api/health", host="10.0.0.1", login=""), 200)

    def test_questions_stop_at_the_hourly_limit(self) -> None:
        with mock.patch.object(engine_app.ask, "answer", return_value={"answer": "a", "ids": []}), \
                mock.patch.object(engine_app.browse, "by_ids", return_value=[]):
            self.assertEqual(self.status("/api/ask", body=b'{"question":"x"}'), 200)
            self.assertEqual(self.status("/api/ask", body=b'{"question":"x"}'), 429)


if __name__ == "__main__":
    unittest.main()
