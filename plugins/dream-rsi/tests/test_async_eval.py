"""Slow-evaluator regression: async/parallel/idempotent evaluation and the run lock (v1.1.1)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
DREAMRSI = os.path.join(PLUGIN, "bin", "dreamrsi")
sys.path.insert(0, os.path.join(PLUGIN, "scripts"))

# Hermeticity (self-discovered 2026-10-26): this file drives the real `dreamrsi` CLI via
# subprocess.run([DREAMRSI, ...]), which inherits this process's environment by default. Unlike
# tests that go through _util.init_toy_task (which patches memory off after init), these tests call
# `dreamrsi init`/`evaluate`/`step` directly and have no hermeticity of their own — they depend
# entirely on run_tests.sh's ambient DREAMRSI_NO_MEMORY=1. Running this module any other way (e.g.
# `python3 -m unittest tests.test_async_eval.SomeTest` directly, without the run_tests.sh wrapper)
# previously wrote real session data into a real Honcho workspace. Force it here too, so this file
# is hermetic no matter how it's invoked.
os.environ["DREAMRSI_NO_MEMORY"] = "1"

from dream_rsi.config import Task  # noqa: E402
from dream_rsi.engines import MockEngine  # noqa: E402
from dream_rsi.state import RunLock, LockHeld  # noqa: E402


def _step(root, *args):
    p = subprocess.run([DREAMRSI, "--root", root, "step", *args], capture_output=True, text=True)
    return json.loads(p.stdout)


class TestAsyncEvaluation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dreamrsi-async-")
        self.root = os.path.join(self.tmp, ".dream-rsi")
        subprocess.run([DREAMRSI, "--root", self.root, "init", "--from-example", "toy-task", "--engine", "mock",
                        "--workers", "3", "--rounds", "1", "--revisions", "1"], capture_output=True, check=True)
        p = os.path.join(self.root, "evaluate.py")
        s = open(p).read().replace("def main():", "def main():\n    import time; time.sleep(1.5)", 1)
        open(p, "w").write(s)

    def test_async_step_returns_immediately_and_records_once(self):
        r = _step(self.root)
        self.assertEqual(r["action"], "spawn_discovery")
        MockEngine(Task.load(self.root)).discovery(r)
        t0 = time.time()
        r = _step(self.root, "--async")
        self.assertEqual(r["action"], "evaluating")
        self.assertTrue(r["running"])
        self.assertLess(time.time() - t0, 1.5, "async step must not block on the evaluator")
        # a second call while the evaluator runs reports progress, never duplicates work
        r2 = _step(self.root)
        self.assertEqual(r2["action"], "evaluating")
        deadline = time.time() + 30
        while r2["action"] == "evaluating" and time.time() < deadline:
            time.sleep(0.5)
            r2 = _step(self.root)
        self.assertNotEqual(r2["action"], "evaluating")
        rs = json.load(open(os.path.join(self.root, "runs", "iter_0001", "rollout_state.json")))
        self.assertEqual(rs["rounds"], 1)
        tree = json.load(open(os.path.join(self.root, "runs", "iter_0001", "tree.json")))
        self.assertEqual(len(tree["nodes"]), 3)
        self.assertFalse(os.path.exists(os.path.join(self.root, "runs", "iter_0001", "evaluating.lock")))

    def _make_single_cell_root(self):
        """A second, independent 1-worker/1-round task with the same sleep-patched evaluate.py, used
        only to measure one evaluation's wall time on this machine right now (startup cost, current
        CPU load) instead of asserting against a fixed constant — see test_parallel_and_idempotent_
        evaluate's baseline-normalized timing (independent review, 2026-10-26: a fixed `< 4.0 s`
        threshold flaked once under CPU load)."""
        tmp = tempfile.mkdtemp(prefix="dreamrsi-async-baseline-")
        root = os.path.join(tmp, ".dream-rsi")
        subprocess.run([DREAMRSI, "--root", root, "init", "--from-example", "toy-task", "--engine", "mock",
                        "--workers", "1", "--rounds", "1", "--revisions", "1"], capture_output=True, check=True)
        p = os.path.join(root, "evaluate.py")
        s = open(p).read().replace("def main():", "def main():\n    import time; time.sleep(1.5)", 1)
        open(p, "w").write(s)
        r = _step(root)
        MockEngine(Task.load(root)).discovery(r)
        return root

    def test_parallel_and_idempotent_evaluate(self):
        # Baseline: time a single 1.5 s evaluation through the exact same `dreamrsi evaluate`
        # command, on this machine, right now — normalizes away process-startup cost and whatever
        # load the box happens to be under, instead of comparing to a fixed wall-clock constant.
        baseline_root = self._make_single_cell_root()
        t0 = time.time()
        bp = subprocess.run([DREAMRSI, "--root", baseline_root, "evaluate", "--pending", "--parallelism", "3"],
                            capture_output=True, text=True)
        baseline = time.time() - t0
        self.assertEqual(len(json.loads(bp.stdout)["evaluated"]), 1)

        r = _step(self.root)
        MockEngine(Task.load(self.root)).discovery(r)
        t0 = time.time()
        p = subprocess.run([DREAMRSI, "--root", self.root, "evaluate", "--pending", "--parallelism", "3"],
                           capture_output=True, text=True)
        parallel = time.time() - t0
        out = json.loads(p.stdout)
        self.assertEqual(len(out["evaluated"]), 3)
        # true parallel execution of 3 equal-cost evaluations costs about one evaluation's worth of
        # wall time; serial would cost about 3x. 2.2x leaves headroom for scheduling/IO noise while
        # still clearly distinguishing "ran in parallel" from "ran one after another".
        self.assertLess(parallel, 2.2 * baseline,
                        f"three parallel 1.5s evaluations took {parallel:.2f}s vs a {baseline:.2f}s "
                        f"single-evaluation baseline (serial would be ~{3 * baseline:.2f}s) — looks serial")
        self.assertLess(parallel, 30.0, "hang guard: parallel evaluation should never take this long")
        p = subprocess.run([DREAMRSI, "--root", self.root, "evaluate", "--pending"], capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout)["evaluated"], [], "already-scored cells are not re-evaluated")
        r = _step(self.root)
        self.assertIn(r["action"], ("spawn_discovery", "spawn_developer", "done"))

    def test_busy_when_lock_held(self):
        with RunLock(os.path.join(self.root, "LOCK"), owner="test"):
            r = _step(self.root)
        self.assertEqual(r["action"], "busy")
        with self.assertRaises(LockHeld):
            with RunLock(os.path.join(self.root, "LOCK"), owner="a"):
                RunLock(os.path.join(self.root, "LOCK"), owner="b").acquire()

    def test_stale_lock_from_dead_pid_is_broken(self):
        path = os.path.join(self.root, "LOCK")
        with open(path, "w") as f:
            json.dump({"owner": "ghost", "pid": 999999, "host": os.uname().nodename, "t": time.time()}, f)
        with RunLock(path, owner="me") as lk:
            self.assertTrue(lk.held)


if __name__ == "__main__":
    unittest.main()


class TestSelfDiscoveredImprovements(unittest.TestCase):
    """Improvements found by the 2026-09-21 self-run (see docs/SELF-RUN-2026-09-21.md)."""

    def test_cold_start_margin_widens_fallback_grid(self):
        from dream_rsi.config import Task
        tmp = tempfile.mkdtemp(prefix="dreamrsi-cs-")
        root = os.path.join(tmp, ".dream-rsi")
        subprocess.run([DREAMRSI, "--root", root, "init", "--from-example", "toy-task", "--engine", "mock",
                        "--workers", "3", "--rounds", "1"], capture_output=True, check=True)
        t = Task.load(root)
        self.assertEqual(t.fallback_branch_count, 4)          # workers + cold_start_margin(1)
        p = os.path.join(root, "task.json"); d = json.load(open(p)); d["grid"] = {"cold_start_margin": 0}; json.dump(d, open(p, "w"))
        self.assertEqual(Task.load(root).fallback_branch_count, 3)

    def test_replay_reports_selection_pressure(self):
        import sys as _s
        _s.path.insert(0, os.path.join(PLUGIN, "scripts"))
        from dream_rsi.tree import DiscoveryTree, Grid, Node, cell_id
        from dream_rsi.replay import replay_world
        from dream_rsi.scoring import ReplayWeights
        src = open(os.path.join(PLUGIN, "templates", "policy_baseline.py")).read()
        # 4 roots, W=3: round 1 must choose 3 of 4 -> pressure; W=4: forced -> none
        nodes = [Node(id=cell_id(b, 0), branch=b, attempt=0, parent_id=None, seq=b, round=1, score=1.0 + b, valid=True,
                      evaluated=True, fail_class="ok") for b in range(4)]
        tree = DiscoveryTree(1, Grid(4, 0), nodes)
        r3 = replay_world(src, tree, 3, 8, 0.5, {}, ReplayWeights())
        r4 = replay_world(src, tree, 4, 8, 0.5, {}, ReplayWeights())
        self.assertTrue(r3["had_selection_pressure"]); self.assertGreaterEqual(r3["pressure_rounds"], 1)
        self.assertFalse(r4["had_selection_pressure"])

    def test_branch_failed_hard_ignores_repairable_and_saturation_classes(self):
        from types import SimpleNamespace as O
        from dream_rsi.observation_signal import branch_failed_hard
        self.assertFalse(branch_failed_hard(O(evaluated=False, fail_class="no_artifact", score=None)))
        self.assertFalse(branch_failed_hard(O(evaluated=False, fail_class="duplicate", score=None)))
        self.assertFalse(branch_failed_hard(O(evaluated=True, fail_class="runtime", score=None)))
        self.assertTrue(branch_failed_hard(O(evaluated=True, fail_class="env", score=None)))
        self.assertFalse(branch_failed_hard(O(evaluated=True, fail_class="ok", score=1.0)))


class TestRunWaitsOnContention(unittest.TestCase):
    """Self-discovered (2026-09-21 self-run, iter4 b02a00): `dreamrsi run` waits on busy/evaluating instead of crashing."""

    def test_run_waits_for_a_held_lock_then_completes(self):
        import argparse
        import contextlib
        import io
        import threading
        from dream_rsi import cli
        tmp = tempfile.mkdtemp(prefix="dreamrsi-runwait-")
        root = os.path.join(tmp, ".dream-rsi")
        subprocess.run([DREAMRSI, "--root", root, "init", "--from-example", "toy-task", "--engine", "mock",
                        "--workers", "2", "--rounds", "1", "--revisions", "1"], capture_output=True, check=True)
        task = Task.load(root)
        lock = RunLock(os.path.join(root, "LOCK"), owner="other-harness")
        lock.acquire()
        threading.Timer(0.4, lock.release).start()
        waits = []
        real_sleep = cli.time.sleep
        cli.time.sleep = lambda s: (waits.append(s), real_sleep(0.1))
        try:
            ns = argparse.Namespace(root=root, engine="mock", model=None, worker=None, iterations=1, max_steps=100, quiet=True)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cli.cmd_run(ns)          # used to raise CliError("unexpected action busy")
        finally:
            cli.time.sleep = real_sleep
        self.assertTrue(waits and waits[0] == 5, f"expected a busy wait of retry_after_sec=5, got {waits}")
        self.assertIn("Dream-RSI report", out.getvalue())
        self.assertEqual(json.load(open(task.state_file()))["phase"], "done")
