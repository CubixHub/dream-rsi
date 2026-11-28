"""Regression test for independent-review BLOCKER 1 (2026-10-26): DREAMRSI_NO_MEMORY must make
every memory backend (the legacy Honcho milestone logger in honcho.py, plus the Honcho/LLM Wiki/
Cognee continual-learning layer) a complete no-op, even when DREAMRSI_HONCHO=1, every
memory.*.enabled flag is explicitly true in task.json, and an ambient HONCHO_WORKSPACE_ID (as set by
every shell in a Honcho-wired project) points at a real-looking workspace.

Reviewer's repro: with DREAMRSI_NO_MEMORY unset, that combination made a `bash run_tests.sh` run
fire 101 real POSTs (workspaces/peers/sessions/messages) into the real `tenstorrent` Honcho
workspace, because honcho.py's HonchoLogger.enabled computed `bool(cfg.get("enabled")) or
DREAMRSI_HONCHO=="1"` with no reference to the kill switch at all.

This drives a representative loop end to end (init -> several `dreamrsi step`-equivalent cycles via
the mock engine, through to "done") against a local HTTP server that counts every request it
receives, with the kill switch on, and asserts it received none.
"""
from __future__ import annotations

import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _util import init_toy_task, fresh_state, drive, make_temp_dir, rmtree  # noqa: E402

from dream_rsi import memory as M  # noqa: E402
from dream_rsi.engines import MockEngine  # noqa: E402
from dream_rsi.honcho import HonchoLogger  # noqa: E402


class _CountingHandler(BaseHTTPRequestHandler):
    """Answers any method/path with 200 and records it — if the kill switch leaks anywhere, this
    sees it, whether it's Honcho's v3 API or the LLM Wiki app's /api/v1 surface."""

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.server.requests.append({"method": self.command, "path": self.path})
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self): self._handle()    # noqa: N802
    def do_POST(self): self._handle()   # noqa: N802

    def log_message(self, fmt, *args):
        pass


class CountingServer:
    def __init__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _CountingHandler)
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @property
    def requests(self):
        return self.server.requests

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


_ENV_KEYS = ("DREAMRSI_NO_MEMORY", "DREAMRSI_HONCHO", "HONCHO_API_URL", "HONCHO_WORKSPACE_ID",
            "HONCHO_WORKSPACE", "DREAMRSI_COGNEE_VENV_PY")


class TestKillSwitchZeroRequests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")
        self.server = CountingServer()
        self._saved_env = {k: os.environ.get(k) for k in _ENV_KEYS}
        # exactly the reviewer's repro: the kill switch ON, but every other signal that could
        # enable a real backend also ON, including the ambient workspace env every TensTorrent
        # shell has set.
        os.environ["DREAMRSI_NO_MEMORY"] = "1"
        os.environ["DREAMRSI_HONCHO"] = "1"
        os.environ["HONCHO_API_URL"] = self.server.url
        os.environ["HONCHO_WORKSPACE_ID"] = "tenstorrent"
        os.environ["HONCHO_WORKSPACE"] = "tenstorrent"
        # a nonexistent "venv" so even a cognee call that somehow slipped past the switch would
        # fail fast on FileNotFoundError rather than ever reaching a real interpreter.
        os.environ["DREAMRSI_COGNEE_VENV_PY"] = "/nonexistent/python"

    def tearDown(self):
        self.server.stop()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        rmtree(self.tmp)

    def _loud_memory_task(self):
        task = init_toy_task(self.root, workers=2, rounds=2, replay_rounds=2, revisions=1)
        m = task.data["memory"]
        m["honcho"]["enabled"] = True            # legacy milestone logger — the actual blocker
        m["honcho"]["base_url"] = self.server.url
        m["honcho"]["recall_enabled"] = True
        m["honcho"]["record_enabled"] = True
        m["llm_wiki"]["enabled"] = True
        m["llm_wiki"]["base_url"] = self.server.url + "/api/v1"
        m["cognee"]["enabled"] = True
        m["cognee"]["write"] = "end_of_run"
        task.save()
        return task

    def test_full_toy_task_loop_emits_zero_requests(self):
        task = self._loud_memory_task()
        st = fresh_state(task)
        engine = MockEngine(task)
        drive(task, st, engine, max_steps=200)   # runs to "done": explore + dream + select
        self.assertEqual(self.server.requests, [], "kill switch leaked a real request")

    def test_honcho_logger_disabled_even_with_enabled_true_and_dreamrsi_honcho_1(self):
        logger = HonchoLogger("task", {"enabled": True, "base_url": self.server.url}, "/tmp/proj")
        self.assertFalse(logger.enabled)
        self.assertFalse(logger.event("iteration_frozen", foo="bar"))
        self.assertEqual(self.server.requests, [])

    def test_memory_config_forces_every_backend_off(self):
        task = self._loud_memory_task()
        cfg = M.MemoryConfig.load(task)
        self.assertFalse(cfg.honcho_enabled_pref)
        self.assertFalse(cfg.recall_enabled_pref)
        self.assertFalse(cfg.record_enabled_pref)
        self.assertFalse(cfg.wiki_enabled_pref)
        from dream_rsi import memory_cognee as MC
        ccfg = MC.CogneeConfig.load(task)
        self.assertFalse(ccfg.enabled_pref)
        self.assertEqual(ccfg.write_mode, "off")


if __name__ == "__main__":
    unittest.main()
