"""Unit tests for dream_rsi.honcho.HonchoLogger (HARNESSES.md "Honcho"): fail-open, never raises,
and posts the expected sequence of requests when a server is actually there."""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from dream_rsi.honcho import HonchoLogger  # noqa: E402
from dream_rsi.memory import DISABLE_ENV  # noqa: E402


def _no_disable_env():
    return os.environ.pop(DISABLE_ENV, None)


def _restore_disable_env(saved):
    if saved is not None:
        os.environ[DISABLE_ENV] = saved


class _RecordingHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 (stdlib naming)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except json.JSONDecodeError:
            body = None
        self.server.requests.append({"path": self.path, "body": body})
        resp = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, fmt, *args):  # silence stdlib request logging
        pass


class TestHonchoLoggerDisabled(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("DREAMRSI_HONCHO", None)

    def tearDown(self):
        if self._saved is not None:
            os.environ["DREAMRSI_HONCHO"] = self._saved

    def test_disabled_by_default_returns_false(self):
        logger = HonchoLogger("task", None, "/tmp/proj")
        self.assertFalse(logger.enabled)
        self.assertFalse(logger.event("iteration_frozen", foo="bar"))


class TestHonchoLoggerUnreachable(unittest.TestCase):
    def setUp(self):
        # this class tests enabled=True actually attempting a request (against an unreachable
        # port); DREAMRSI_NO_MEMORY (set by run_tests.sh) would otherwise make that a no-op.
        self._saved_disable = _no_disable_env()

    def tearDown(self):
        _restore_disable_env(self._saved_disable)

    def test_enabled_but_unreachable_returns_false_never_raises(self):
        logger = HonchoLogger("task", {"enabled": True, "base_url": "http://127.0.0.1:9"}, "/tmp/proj")
        try:
            result = logger.event("iteration_frozen", foo="bar")
        except Exception as e:  # noqa: BLE001
            self.fail(f"HonchoLogger.event() raised {type(e).__name__}: {e}")
        self.assertFalse(result)
        self.assertIsNotNone(logger.last_error)


class TestHonchoLoggerLiveServer(unittest.TestCase):
    def setUp(self):
        self._saved_disable = _no_disable_env()   # see TestHonchoLoggerUnreachable.setUp
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingHandler)
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        _restore_disable_env(self._saved_disable)

    def test_event_posts_setup_then_message_with_peer_id(self):
        logger = HonchoLogger("mytask", {"enabled": True, "base_url": self.base_url,
                                          "workspace": "ws1", "peer": "peer1", "session": "sess1"},
                               "/tmp/proj")
        result = logger.event("iteration_frozen", foo="bar")
        self.assertTrue(result, logger.last_error)

        reqs = self.server.requests
        paths = [r["path"] for r in reqs]
        self.assertEqual(paths, [
            "/v3/workspaces",
            "/v3/workspaces/ws1/peers",
            "/v3/workspaces/ws1/sessions",
            "/v3/workspaces/ws1/sessions/sess1/messages",
        ])
        messages_body = reqs[-1]["body"]
        self.assertEqual(messages_body["messages"][0]["peer_id"], "peer1")

        # A second event() call reuses the already-ensured workspace/peer/session.
        result2 = logger.event("policy_selected", version="v1")
        self.assertTrue(result2, logger.last_error)
        self.assertEqual(len(self.server.requests), 5)
        self.assertEqual(self.server.requests[-1]["path"], "/v3/workspaces/ws1/sessions/sess1/messages")


if __name__ == "__main__":
    unittest.main()
