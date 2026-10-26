"""End-to-end CLI step flow with the mock worker (no network, no real agent calls, no memory)."""
import json
import os
import shutil
import tempfile
import unittest

from discovery_rsi import cli as CLI
from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore
from discovery_rsi import state as S


class TestCliFlow(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="discoveryrsi-cliflow-")
        self.run_dir = os.path.join(self.root, ".discovery-rsi")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _init(self, **overrides):
        import argparse
        ns = argparse.Namespace(root=self.run_dir, force=False, from_example=None, name="cliflow",
                                worker="mock", rounds=2, fanout=2, max_cycles=1)
        CLI.cmd_init(ns)
        task = Task.load(self.run_dir)
        task.data["memory"] = {"honcho": {"enabled": False}, "llm_wiki": {"enabled": False},
                               "cognee": {"enabled": False}, "recall": {"max_chars": 0}}
        task.data["critique_pairs"] = 2
        task.data["harness_replay"]["enabled"] = overrides.get("harness_replay_enabled", False)
        task.save()
        return task

    def test_full_mock_run_reaches_done_and_produces_records(self):
        task = self._init()
        from discovery_rsi.engines import run_headless
        action = run_headless(task, worker="mock", max_steps=500, quiet=True)
        self.assertEqual(action["action"], "done")
        store = RecordStore(task)
        self.assertGreaterEqual(len(store.nodes()), 2)
        self.assertGreaterEqual(len(store.compiled()), 1)
        st = S._state_load(task)
        self.assertEqual(st["phase"], "done")
        self.assertTrue(os.path.isfile(task.credit_ledger_file(0)))

    def test_step_is_idempotent_when_dry(self):
        task = self._init()
        a1 = S.compute_step(task, dry=True)
        a2 = S.compute_step(task, dry=True)
        self.assertEqual(a1["action"], a2["action"])

    def test_harness_replay_cycle_completes_with_mock(self):
        task = self._init(harness_replay_enabled=True)
        from discovery_rsi.engines import run_headless
        action = run_headless(task, worker="mock", max_steps=1000, quiet=True)
        self.assertEqual(action["action"], "done")
        import discovery_rsi.harness as H
        self.assertGreaterEqual(H.current_version(task), 0)
        lineage = json.load(open(task.path("harness", "lineage.json")))
        self.assertIn("v000", lineage)


if __name__ == "__main__":
    unittest.main()
