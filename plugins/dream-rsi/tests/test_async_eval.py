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

    def test_parallel_and_idempotent_evaluate(self):
        r = _step(self.root)
        MockEngine(Task.load(self.root)).discovery(r)
        t0 = time.time()
        p = subprocess.run([DREAMRSI, "--root", self.root, "evaluate", "--pending", "--parallelism", "3"],
                           capture_output=True, text=True)
        out = json.loads(p.stdout)
        self.assertEqual(len(out["evaluated"]), 3)
        self.assertLess(time.time() - t0, 4.0, "three 1.5 s evaluations in parallel must take well under 4.5 s")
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
