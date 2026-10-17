"""Unit tests for dream_rsi.policy_runner (SPEC S6/DESIGN D6: the sandboxed policy subprocess)."""
from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from dream_rsi.policy_runner import run_policy
from dream_rsi.tree import DiscoveryTree, Grid, Node, cell_id

TEMPLATES_DIR = os.path.join(ROOT, "templates")
BASELINE_POLICY = os.path.join(TEMPLATES_DIR, "policy_baseline.py")

FAST_LIMITS = {"wall_sec": 15, "cpu_sec": 10, "mem_mb": 256}


def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def small_tree():
    nodes = [
        Node(id="b00a00", branch=0, attempt=0, parent_id=None, seq=0, round=1, score=0.5,
             raw_score=0.5, valid=True, evaluated=True, fail_class="ok"),
        Node(id="b00a01", branch=0, attempt=1, parent_id="b00a00", seq=1, round=1, score=0.7,
             raw_score=0.7, valid=True, evaluated=True, fail_class="ok"),
        Node(id="b01a00", branch=1, attempt=0, parent_id=None, seq=2, round=1, score=0.3,
             raw_score=0.3, valid=True, evaluated=True, fail_class="ok"),
    ]
    return DiscoveryTree(1, Grid(branch_count=2, refine_count=1), nodes)


def replay_request(policy_source, tree=None, workers=2, round_limit=5, baseline_score=0.4, config=None):
    tree = tree or small_tree()
    return {
        "mode": "replay", "policy_source": policy_source, "tree": tree.to_dict(),
        "workers": workers, "round_limit": round_limit, "baseline_score": baseline_score,
        "executed_batches": [], "config": dict(config or {}), "budget": None, "directions": [],
    }


class TestReplayMode(unittest.TestCase):
    def test_baseline_policy_replay_returns_ok_with_a_trajectory(self):
        src = read(BASELINE_POLICY)
        out = run_policy(replay_request(src), FAST_LIMITS)
        self.assertEqual(out.get("status"), "ok", out)
        result = out["result"]
        self.assertIn("revealed", result)
        self.assertIn("trail", result)
        self.assertIn("batches", result)
        self.assertGreaterEqual(result["probes"], 1)
        self.assertIsNotNone(result["best"])

    def test_determinism_byte_identical_across_two_runs(self):
        src = read(BASELINE_POLICY)
        req1 = replay_request(src)
        req2 = replay_request(src)   # independent dict/tree serialization
        out1 = run_policy(req1, FAST_LIMITS)
        out2 = run_policy(req2, FAST_LIMITS)
        self.assertEqual(out1["status"], "ok")
        self.assertEqual(out2["status"], "ok")
        r1 = dict(out1["result"])
        r2 = dict(out2["result"])
        self.assertEqual(json.dumps(r1.get("trail"), sort_keys=True), json.dumps(r2.get("trail"), sort_keys=True))
        self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))

    def test_policy_raising_inside_solve_is_disqualified(self):
        src = (
            "NAME = 'OptimalPolicy'\n"
            "class OptimalPolicy:\n"
            "    def __init__(self, config=None):\n"
            "        pass\n"
            "    def plan_grid(self, context):\n"
            "        return None\n"
            "    def solve(self, question, budget=None):\n"
            "        raise RuntimeError('boom')\n"
        )
        out = run_policy(replay_request(src), FAST_LIMITS)
        self.assertEqual(out.get("status"), "disqualified", out)
        self.assertIn("boom", out.get("reason", ""))

    def test_infinite_loop_is_disqualified_by_the_wall_clock(self):
        src = (
            "NAME = 'OptimalPolicy'\n"
            "class OptimalPolicy:\n"
            "    def __init__(self, config=None):\n"
            "        pass\n"
            "    def plan_grid(self, context):\n"
            "        return None\n"
            "    def solve(self, question, budget=None):\n"
            "        while True:\n"
            "            pass\n"
        )
        out = run_policy(replay_request(src), {"wall_sec": 2, "cpu_sec": 2, "mem_mb": 256})
        self.assertEqual(out.get("status"), "disqualified", out)


class TestPlanGridMode(unittest.TestCase):
    def _plan_request(self, policy_source, **ctx_overrides):
        ctx = {
            "hard_max_branch_count": 8, "hard_max_refine_count": 8, "max_workers": 4,
            "fallback_branch_count": 3, "fallback_refine_count": 2, "history": [],
        }
        ctx.update(ctx_overrides)
        return {"mode": "plan_grid", "policy_source": policy_source, "context": ctx, "config": {}}

    def test_valid_plan_is_accepted(self):
        src = read(BASELINE_POLICY)
        out = run_policy(self._plan_request(src), FAST_LIMITS)
        self.assertEqual(out.get("status"), "ok", out)
        result = out["result"]
        self.assertIn("branch_count", result)
        self.assertIn("refine_count", result)
        self.assertGreaterEqual(result["branch_count"], 1)
        self.assertLessEqual(result["branch_count"], 8)

    def test_out_of_range_plan_is_rejected(self):
        src = (
            "NAME = 'OptimalPolicy'\n"
            "from dream_rsi.policy_api import GridPlan\n"
            "class OptimalPolicy:\n"
            "    def __init__(self, config=None):\n"
            "        pass\n"
            "    def plan_grid(self, context):\n"
            "        return GridPlan(999, 0, 'x')\n"
            "    def solve(self, question, budget=None):\n"
            "        return None\n"
        )
        out = run_policy(self._plan_request(src), FAST_LIMITS)
        self.assertEqual(out.get("status"), "disqualified", out)
        self.assertIn("plan_grid", out.get("reason", ""))



class TestSandboxHook(unittest.TestCase):
    """DREAMRSI_POLICY_SANDBOX: an opt-in executable that wraps the child command."""

    def setUp(self):
        import tempfile
        self._old = os.environ.pop("DREAMRSI_POLICY_SANDBOX", None)
        self._tmpdir = tempfile.TemporaryDirectory(prefix="dreamrsi-hook-test-")
        self.tmp = self._tmpdir.name

    def tearDown(self):
        self._tmpdir.cleanup()
        os.environ.pop("DREAMRSI_POLICY_SANDBOX", None)
        if self._old is not None:
            os.environ["DREAMRSI_POLICY_SANDBOX"] = self._old

    def _wrapper(self, body):
        path = os.path.join(self.tmp, "wrap.sh")
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)
        return path

    def test_wrapper_receives_the_child_command_and_result_is_unchanged(self):
        marker = os.path.join(self.tmp, "called")
        os.environ["DREAMRSI_POLICY_SANDBOX"] = self._wrapper(
            f'printf "%s\\n" "$@" > {marker}\nexec "$@"\n')
        out = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        self.assertEqual(out.get("status"), "ok", out)
        args = read(marker).split("\n")
        self.assertEqual(args[1:3], ["-I", "-B"])
        self.assertTrue(args[3].endswith("_policy_child.py"))
        os.environ.pop("DREAMRSI_POLICY_SANDBOX")
        unwrapped = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        self.assertEqual(json.dumps(out["result"], sort_keys=True),
                         json.dumps(unwrapped["result"], sort_keys=True))

    def test_non_executable_wrapper_is_an_error_not_a_silent_fallback(self):
        os.environ["DREAMRSI_POLICY_SANDBOX"] = os.path.join(self.tmp, "missing.sh")
        out = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        self.assertEqual(out.get("status"), "error", out)
        self.assertIn("DREAMRSI_POLICY_SANDBOX", out.get("reason", ""))

    def test_child_runs_under_a_bwrap_wrapper(self):
        import shutil
        import subprocess
        if not shutil.which("bwrap"):
            self.skipTest("bwrap not installed")
        if subprocess.run(["bwrap", "--ro-bind", "/", "/", "true"], capture_output=True).returncode != 0:
            self.skipTest("bwrap cannot create namespaces here")
        os.environ["DREAMRSI_POLICY_SANDBOX"] = self._wrapper(
            'pkg=$(dirname "$(dirname "$4")")\n'
            'exec bwrap --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib '
            '--symlink usr/lib64 /lib64 --proc /proc --dev /dev --tmpfs /tmp '
            '--ro-bind "$pkg" "$pkg" --bind "$PWD" "$PWD" --chdir "$PWD" '
            '--unshare-all --die-with-parent --new-session -- "$@"\n')
        out = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        self.assertEqual(out.get("status"), "ok", out)

    def test_child_applies_the_process_cap_when_wrapped(self):
        marker = os.path.join(self.tmp, "env")
        os.environ["DREAMRSI_POLICY_SANDBOX"] = self._wrapper(
            f'printf "%s" "$DREAMRSI_CHILD_NPROC" > {marker}\nexec "$@"\n')
        out = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        self.assertEqual(out.get("status"), "ok", out)
        self.assertEqual(read(marker), "64")

    def test_relative_and_directory_wrappers_are_errors(self):
        os.environ["DREAMRSI_POLICY_SANDBOX"] = self.tmp
        self.assertEqual(run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS).get("status"), "error")
        os.environ["DREAMRSI_POLICY_SANDBOX"] = "./no-such-wrapper.sh"
        self.assertEqual(run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS).get("status"), "error")

    def test_existing_relative_wrapper_is_resolved_against_the_parent_cwd(self):
        self._wrapper('exec "$@"\n')
        old = os.getcwd()
        os.chdir(self.tmp)
        try:
            os.environ["DREAMRSI_POLICY_SANDBOX"] = "./wrap.sh"
            out = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        finally:
            os.chdir(old)
        self.assertEqual(out.get("status"), "ok", out)

    def test_wrapper_setup_failure_is_an_error_not_a_disqualification(self):
        os.environ["DREAMRSI_POLICY_SANDBOX"] = self._wrapper('echo "setup failed" >&2\nexit 125\n')
        out = run_policy(replay_request(read(BASELINE_POLICY)), FAST_LIMITS)
        self.assertEqual(out.get("status"), "error", out)


if __name__ == "__main__":
    unittest.main()
