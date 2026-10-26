"""Unit tests for dream_rsi.mcp_server: stdio JSON-RPC protocol driven in-process
(HARNESSES.md "MCP server"). Every tools/call shells out to the real `bin/dreamrsi` CLI
(no network, no LLM), so these are still fast, local, and deterministic (mock engine)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

# Hermeticity (self-discovered 2026-10-26, same incident as test_async_eval.py): this file drives
# the real `dreamrsi` CLI (via cli.main() in-process and via mcp_server's own subprocess calls to
# bin/dreamrsi), both of which read os.environ directly and have no hermeticity of their own
# otherwise — they depend entirely on run_tests.sh's ambient DREAMRSI_NO_MEMORY=1. Force it here
# too so this file is hermetic no matter how it's invoked.
os.environ["DREAMRSI_NO_MEMORY"] = "1"

from dream_rsi import cli, mcp_server  # noqa: E402


def rpc(requests):
    """Feed newline-delimited JSON-RPC `requests` (list of dicts) through mcp_server.serve()
    in-process and return the parsed JSON responses, in order (notifications produce none)."""
    stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout = io.StringIO()
    mcp_server.serve(stdin=stdin, stdout=stdout)
    lines = [ln for ln in stdout.getvalue().splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines]


class TestBasicProtocol(unittest.TestCase):
    def test_initialize(self):
        [resp] = rpc([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}])
        self.assertEqual(resp["id"], 1)
        result = resp["result"]
        self.assertEqual(result["serverInfo"], mcp_server.SERVER_INFO)
        self.assertIn("tools", result["capabilities"])

    def test_ping(self):
        [resp] = rpc([{"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}}])
        self.assertEqual(resp["result"], {})

    def test_tools_list_contains_ten_dreamrsi_tools(self):
        # The server also merges in discovery_rsi's own tools (docs/DISCOVERY-RSI.md) when that
        # package is importable, so this only asserts dream-rsi's own ten are all present.
        [resp] = rpc([{"jsonrpc": "2.0", "id": 3, "method": "tools/list"}])
        tools = resp["result"]["tools"]
        names = {t["name"] for t in tools}
        expected = {"dreamrsi_protocol", "dreamrsi_init", "dreamrsi_step", "dreamrsi_status",
                   "dreamrsi_report", "dreamrsi_replay", "dreamrsi_loop", "dreamrsi_run_start",
                   "dreamrsi_run_status", "dreamrsi_evaluate"}
        self.assertTrue(expected.issubset(names))
        self.assertGreaterEqual(len(tools), 10)

    def test_unknown_method_returns_dash_32601(self):
        [resp] = rpc([{"jsonrpc": "2.0", "id": 4, "method": "bogus/method"}])
        self.assertNotIn("result", resp)
        self.assertEqual(resp["error"]["code"], -32601)

    def test_notification_produces_no_output(self):
        responses = rpc([
            {"jsonrpc": "2.0", "method": "ping", "params": {}},   # no "id" key -> notification
            {"jsonrpc": "2.0", "id": 99, "method": "ping", "params": {}},
        ])
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]["id"], 99)


class TestStatusNoRun(unittest.TestCase):
    """The clean "no run resolvable" path inside call_tool (no subprocess involved): neither
    root nor project_dir given, and cwd has no discoverable .dream-rsi/task.json above it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dreamrsi-mcp-norun-")
        self.old_cwd = os.getcwd()
        self.saved_env = {k: os.environ.pop(k, None) for k in ("DREAMRSI_ROOT", "CLAUDE_PROJECT_DIR")}
        os.chdir(self.tmp)

    def tearDown(self):
        os.chdir(self.old_cwd)
        for k, v in self.saved_env.items():
            if v is not None:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_status_no_run_is_error(self):
        [resp] = rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "dreamrsi_status", "arguments": {}}}])
        content = resp["result"]["content"][0]["text"]
        self.assertTrue(content.startswith("error:"), content)
        self.assertTrue(resp["result"]["isError"])


class TestToolsCallWithRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dreamrsi-mcp-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _init_toy_project(self, name="proj"):
        proj = os.path.join(self.tmp, name)
        root = os.path.join(proj, ".dream-rsi")
        os.makedirs(proj)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = cli.main(["--root", root, "init", "--from-example", "toy-task", "--engine", "mock"])
        self.assertEqual(rc, 0)
        return proj

    def test_status_real_run_contains_task_name(self):
        proj = self._init_toy_project()
        [resp] = rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "dreamrsi_status", "arguments": {"project_dir": proj}}}])
        content = resp["result"]["content"][0]["text"]
        self.assertIn("toy-task", content)

    def test_protocol_mentions_step(self):
        [resp] = rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "dreamrsi_protocol", "arguments": {}}}])
        content = resp["result"]["content"][0]["text"]
        self.assertTrue("dreamrsi_step" in content or "step" in content, content)

    def test_run_start_then_poll_to_done(self):
        proj = self._init_toy_project("proj-run")
        [start_resp] = rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "dreamrsi_run_start",
                                       "arguments": {"project_dir": proj, "engine": "mock", "iterations": 1}}}])
        start_text = start_resp["result"]["content"][0]["text"]
        job = json.loads(start_text)["job"]

        deadline = time.time() + 90
        status, poll_text = "running", ""
        while time.time() < deadline and status == "running":
            [poll_resp] = rpc([{"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                               "params": {"name": "dreamrsi_run_status", "arguments": {"job": job}}}])
            poll_text = poll_resp["result"]["content"][0]["text"]
            status = json.loads(poll_text)["status"]
            if status == "running":
                time.sleep(0.5)
        self.assertEqual(status, "done", poll_text)


if __name__ == "__main__":
    unittest.main()
