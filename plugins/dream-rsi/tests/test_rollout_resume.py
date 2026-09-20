"""Integration tests for the online rollout + stepper resume (SPEC S9, S14.2).

Uses the toy example with the mock engine (no network, no LLM). ``cli.compute_step`` is driven
manually so the test controls exactly when discovery agents "run" (via ``engines.MockEngine``).
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from _util import init_toy_task, drive, make_temp_dir, rmtree

from dream_rsi import cli
from dream_rsi.config import Task
from dream_rsi.state import State
from dream_rsi import rollout as R
from dream_rsi.tree import DiscoveryTree, read_json
from dream_rsi.engines import MockEngine


class TestIdempotentWaitingAndForce(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")
        self.task = init_toy_task(self.root, workers=2, rounds=2, replay_rounds=2, revisions=1)

    def tearDown(self):
        rmtree(self.tmp)

    def test_waiting_is_idempotent_and_force_evaluates_missing_as_no_artifact(self):
        st = State(self.task.state_file())

        # first call: starts the iteration and materializes round 1's batch.
        a1 = cli.compute_step(self.task, st, dry=False, force=False)
        self.assertEqual(a1["action"], "spawn_discovery")
        self.assertFalse(a1["waiting"])
        cells1 = sorted(c["cell"] for c in a1["cells"])
        self.assertTrue(cells1)

        # root cells' workspaces are seeded with a *copy* of the baseline's artifact (so an agent
        # can refine it in place) — simulate "no agent has touched this cell yet" by removing that
        # inherited artifact, exactly as if the workspace were still empty.
        for c in a1["cells"]:
            p = os.path.join(c["node_dir"], self.task["eval_program"])
            if os.path.isfile(p):
                os.remove(p)

        # second call, without running any agent: idempotent, same missing cells, waiting=True.
        a2 = cli.compute_step(self.task, st, dry=False, force=False)
        self.assertEqual(a2["action"], "spawn_discovery")
        self.assertTrue(a2["waiting"])
        cells2 = sorted(c["cell"] for c in a2["cells"])
        self.assertEqual(cells1, cells2)

        # a third, non-forced call changes nothing further (still waiting on the same cells).
        a3 = cli.compute_step(self.task, st, dry=False, force=False)
        self.assertEqual(sorted(c["cell"] for c in a3["cells"]), cells1)

        # --force evaluates the pending batch as-is: missing artifacts score as no_artifact.
        cli.compute_step(self.task, st, dry=False, force=True)
        it_dir = self.task.iteration_dir(int(st["iteration"]))
        tree = DiscoveryTree.load(R.tree_path(it_dir))
        for cid in cells1:
            node = tree.get(cid)
            self.assertIsNotNone(node, cid)
            self.assertEqual(node.fail_class, "no_artifact")
            self.assertFalse(node.evaluated)
            self.assertIsNone(node.score)


class TestCrashResume(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")
        self.task = init_toy_task(self.root, workers=2, rounds=2, replay_rounds=2, revisions=1)

    def tearDown(self):
        rmtree(self.tmp)

    def test_fresh_task_and_state_reload_continues_with_identical_batches(self):
        task = Task.load(self.root)
        st = State(task.state_file())
        engine = MockEngine(task)

        # run exactly one full round (spawn_discovery -> engine runs it) so something is on disk.
        a1 = cli.compute_step(task, st, dry=False, force=False)
        self.assertEqual(a1["action"], "spawn_discovery")
        engine.discovery(a1)
        a2 = cli.compute_step(task, st, dry=False, force=False)   # evaluates round 1, advances
        it_dir = task.iteration_dir(1)
        rs_before = read_json(R.rstate_path(it_dir))
        batches_before = list(rs_before["executed_batches"])
        self.assertEqual(len(batches_before), 1)

        # simulate a crash: throw away the in-memory Task/State objects and reload from disk.
        del task, st
        task2 = Task.load(self.root)
        st2 = State(task2.state_file())
        self.assertEqual(st2["iteration"], 1)

        # continue driving to completion purely from what's on disk.
        actions = drive(task2, st2, MockEngine(task2), max_steps=200)
        self.assertEqual(actions[-1]["action"], "done")

        rs_after = read_json(R.rstate_path(it_dir))
        # the prefix recorded before the "crash" must be untouched after resuming.
        self.assertEqual(rs_after["executed_batches"][: len(batches_before)], batches_before)
        self.assertEqual(rs_after["status"], "frozen")

        # the online stepper never desynchronized: no disqualification/nondeterminism was logged.
        log_path = task2.log_file()
        if os.path.isfile(log_path):
            with open(log_path, "r", encoding="utf-8") as f:
                log_text = f.read()
            self.assertNotIn("policy_failed_online", log_text)


if __name__ == "__main__":
    unittest.main()
