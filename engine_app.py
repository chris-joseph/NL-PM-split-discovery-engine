#!/usr/bin/env python3
"""Serve the discovery dashboard and its Records, Sources and Ask pages.

By default only this machine can reach it. To put it on a server, set in the environment or .env:

  HOST            address to listen on (0.0.0.0 inside a container)
  APP_HOSTS       public host names to answer to, comma separated
  APP_AUTH_USER   user name and password asked of every visitor
  APP_AUTH_PASS
  APP_PUBLIC=1    listen beyond this machine without a password
  ASK_PER_HOUR    most questions answered per hour, across all visitors (default 60)
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from src.engine import ask, browse
from src.engine.build import DASHBOARD, DB_PATH
from src.engine.env import load_env_file

MAX_BODY = 4096
# The dashboard file hides its page links, which lead nowhere when the file is opened by itself.
HIDDEN_NAV = b'<nav id="pages" aria-label="Pages" hidden>'
SHOWN_NAV = b'<nav id="pages" aria-label="Pages">'
LOOPBACK = ("127.0.0.1", "localhost")

_asked: deque[float] = deque()
_asked_lock = threading.Lock()


def allowed_hosts() -> set[str]:
    named = os.environ.get("APP_HOSTS", "").split(",")
    return {*LOOPBACK, *(name.strip().lower() for name in named if name.strip())}


def password_set() -> bool:
    return bool(os.environ.get("APP_AUTH_USER") and os.environ.get("APP_AUTH_PASS"))


def may_ask(now: float | None = None) -> bool:
    """Count one question against the hourly limit, which protects the model key."""
    now = time.monotonic() if now is None else now
    with _asked_lock:
        while _asked and now - _asked[0] >= 3600:
            _asked.popleft()
        if len(_asked) >= int(os.environ.get("ASK_PER_HOUR") or 60):
            return False
        _asked.append(now)
        return True


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str, filename: str = "",
              extra: tuple[tuple[str, str], ...] = ()) -> None:
        self.send_response(status)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        for name, value in extra:
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, value: dict, extra: tuple[tuple[str, str], ...] = ()) -> None:
        self._send(status, json.dumps(value).encode("utf-8"), "application/json; charset=utf-8", extra=extra)

    def _refused(self) -> bool:
        """Answer and return True when this request must not be served."""
        # Refuse other host names so a web page cannot reach this server through DNS rebinding.
        if self.headers.get("Host", "").split(":")[0].lower() not in allowed_hosts():
            self._json(403, {"error": "unknown host name"})
            return True
        if not password_set():
            return False
        expected = f"{os.environ['APP_AUTH_USER']}:{os.environ['APP_AUTH_PASS']}".encode("utf-8")
        given = b"Basic " + base64.b64encode(expected)
        if hmac.compare_digest(self.headers.get("Authorization", "").encode("utf-8"), given):
            return False
        self._json(401, {"error": "password needed"}, (("WWW-Authenticate", 'Basic realm="discovery"'),))
        return True

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()  # uptime checks ask for headers only; _send leaves the body out

    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        if url.path == "/api/health":  # open, so that a host can check the server is up
            return self._json(200, {"ok": True})
        if self._refused():
            return None
        query = {name: values[0][:300] for name, values in parse_qs(url.query).items()}
        if url.path in ("/records", "/sources", "/ask", "/api/records", "/api/sources", "/api/records.csv"):
            if not DB_PATH.exists():
                return self._json(404, {"error": "Run: python engine.py build"})
            if url.path == "/api/records":
                return self._json(200, browse.records(query))
            if url.path == "/api/sources":
                return self._json(200, browse.sources())
            if url.path == "/api/records.csv":
                body = browse.export_csv(query).encode("utf-8")
                return self._send(200, body, "text/csv; charset=utf-8", "records.csv")
            return self._send(200, browse.page().encode("utf-8"), "text/html; charset=utf-8")
        if url.path in ("/", "/index.html"):
            if not DASHBOARD.exists():
                return self._json(404, {"error": "Run: python engine.py build"})
            page = DASHBOARD.read_bytes().replace(HIDDEN_NAV, SHOWN_NAV, 1)
            return self._send(200, page, "text/html; charset=utf-8")
        return self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self._refused():
            return None
        if self.path != "/api/ask":
            return self._json(404, {"error": "not found"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._json(415, {"error": "send JSON"})
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= MAX_BODY:
                raise ValueError
            question = str(json.loads(self.rfile.read(length))["question"]).strip()[:300]
        except (ValueError, KeyError, TypeError):
            return self._json(400, {"error": "expected {\"question\": \"...\"}"})
        if not question:
            return self._json(400, {"error": "the question is empty"})
        if not may_ask():
            return self._json(429, {"error": "Too many questions this hour. Try again later."})
        try:
            result = ask.answer(question)
        except Exception as error:  # the model call can fail in many ways; report the type only
            self.log_error("ask failed: %s", type(error).__name__)
            return self._json(502, {"error": f"The model call failed ({type(error).__name__})."})
        return self._json(200, {**result, "records": browse.by_ids(result["ids"])})


def main() -> None:
    load_env_file()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8090))
    args = parser.parse_args()
    host = os.environ.get("HOST") or "127.0.0.1"
    if host not in LOOPBACK and not password_set() and os.environ.get("APP_PUBLIC") != "1":
        parser.error("set APP_AUTH_USER and APP_AUTH_PASS, or APP_PUBLIC=1 to serve without a password")
    server = ThreadingHTTPServer((host, args.port), Handler)
    print(f"Dashboard: http://{host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
