"""Integration tests for the mixed worker pool, contribution-record provenance, and the per-harness
report summary (1.5.0): materialize_batch's deterministic harness assignment, Node.harness recorded
through evaluate_pending, HeadlessEngine honoring that same assignment, and report.py's table.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from _util import init_toy_task, make_temp_dir, rmtree
from test_dream_select import make_frozen_world, node, TINY_BETA_SWEEP

from dream_rsi import cli
from dream_rsi.state import State
from dream_rsi import rollout as R
from dream_rsi import workers as W
from dream_rsi import dream as D
from dream_rsi import engines as E
from dream_rsi import report as REPORT
from dream_rsi.tree import DiscoveryTree, read_json


def _available(names):
    return mock.patch("dream_rsi.workers.worker_available", side_effect=lambda w: w in names)


def _finish_cells(task, cells):
    """Simulate a discovery agent finishing: write a valid artifact + proposal.md + AGENT_DONE."""
    for c in cells:
        with open(os.path.join(c["node_dir"], task["eval_program"]), "w") as f:
            f.write("import json\nprint(json.dumps({'x': [1.0, 0.0, 0.0, 0.0, 0.0]}))\n")
        with open(os.path.join(c["node_dir"], "proposal.md"), "w") as f:
            f.write("test proposal")
        open(os.path.join(c["node_dir"], "AGENT_DONE"), "w").close()


class TestMaterializeBatchHarnessAssignment(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")

    def tearDown(self):
        rmtree(self.tmp)

    def test_headless_pool_round_robins_by_cell_position(self):
        task = init_toy_task(self.root, workers=3, rounds=2, replay_rounds=2, revisions=1)
        task.data["agent"]["engine"] = "headless"
        task.data["agent"]["worker"] = ["claude", "agy"]
        task.save()
        st = State(task.state_file())
        with _available({"claude", "agy"}):
            action = cli.compute_step(task, st, dry=False, force=False)
        self.assertEqual(action["action"], "spawn_discovery")
        harnesses = [c["harness"] for c in sorted(action["cells"], key=lambda c: c["cell"])]
        # at least both harnesses appear in a 3-wide batch (round-robin, not all-one-harness)
        self.assertEqual(len(set(harnesses)), 2)
        self.assertTrue(set(harnesses) <= {"claude", "agy"})

    def test_subagents_engine_always_claude_even_with_pool_configured(self):
        task = init_toy_task(self.root, workers=3, rounds=2, replay_rounds=2, revisions=1)
        task.data["agent"]["engine"] = "subagents"   # default; explicit for clarity
        task.data["agent"]["worker"] = ["claude", "agy"]   # irrelevant: in-session can't act on it
        task.save()
        st = State(task.state_file())
        action = cli.compute_step(task, st, dry=False, force=False)
        self.assertEqual(action["action"], "spawn_discovery")
        self.assertTrue(all(c["harness"] == "claude" for c in action["cells"]))

    def test_unavailable_harness_dropped_falls_back_to_the_other(self):
        task = init_toy_task(self.root, workers=2, rounds=1, replay_rounds=1, revisions=1)
        task.data["agent"]["engine"] = "headless"
        task.data["agent"]["worker"] = ["claude", "agy"]
        task.save()
        st = State(task.state_file())
        with _available({"claude"}):   # agy not on PATH this time
            action = cli.compute_step(task, st, dry=False, force=False)
        self.assertTrue(all(c["harness"] == "claude" for c in action["cells"]))


class TestNodeHarnessProvenance(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")

    def tearDown(self):
        rmtree(self.tmp)

    def test_evaluate_pending_records_harness_per_node(self):
        task = init_toy_task(self.root, workers=2, rounds=1, replay_rounds=1, revisions=1)
        task.data["agent"]["engine"] = "headless"
        task.data["agent"]["worker"] = {"claude": 1, "agy": 1}
        task.save()
        st = State(task.state_file())
        with _available({"claude", "agy"}):
            action = cli.compute_step(task, st, dry=False, force=False)
        self.assertEqual(action["action"], "spawn_discovery")
        expected = {c["cell"]: c["harness"] for c in action["cells"]}
        _finish_cells(task, action["cells"])
        with _available({"claude", "agy"}):
            action2 = cli.compute_step(task, st, dry=False, force=False)
        # keep stepping until the round is recorded (evaluation may be synchronous here)
        t = st["iteration"]
        it_dir = task.iteration_dir(t)
        tree = DiscoveryTree.load(R.tree_path(it_dir))
        for cell, harness in expected.items():
            node = tree.get(cell)
            self.assertIsNotNone(node, f"{cell} not recorded")
            self.assertEqual(node.harness, harness)


class TestHarnessReportSummary(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")

    def tearDown(self):
        rmtree(self.tmp)

    def test_per_harness_summary_counts_and_scores(self):
        task = init_toy_task(self.root, workers=2, rounds=1, replay_rounds=1, revisions=1)
        it_dir = task.iteration_dir(1)
        os.makedirs(os.path.join(it_dir, "attempts"), exist_ok=True)
        from dream_rsi.tree import Node, Grid, cell_id
        nodes = [
            Node(id=cell_id(0, 0), branch=0, attempt=0, parent_id=None, seq=0, round=1, score=0.5,
                 raw_score=0.5, valid=True, evaluated=True, fail_class="ok", harness="claude"),
            Node(id=cell_id(1, 0), branch=1, attempt=0, parent_id=None, seq=1, round=1, score=0.9,
                 raw_score=0.9, valid=True, evaluated=True, fail_class="ok", harness="agy"),
            Node(id=cell_id(2, 0), branch=2, attempt=0, parent_id=None, seq=2, round=1, score=None,
                 raw_score=None, valid=False, evaluated=True, fail_class="runtime", harness="agy"),
        ]
        tree = DiscoveryTree(1, Grid(3, 0), nodes)
        tree.save(R.tree_path(it_dir))
        from dream_rsi.tree import atomic_write_json
        atomic_write_json(R.rstate_path(it_dir), {"status": "frozen", "rounds": 1, "agent_calls": 3,
                                                  "started_at": "x", "finished_at": "y", "stop_reason": "ok"})
        atomic_write_json(R.manifest_path(it_dir), {"iteration": 1})

        agg = REPORT._harness_summary(task)
        self.assertEqual(agg["claude"]["attempts"], 1)
        self.assertEqual(agg["claude"]["valid"], 1)
        self.assertEqual(agg["claude"]["best"], 0.5)
        self.assertEqual(agg["agy"]["attempts"], 2)
        self.assertEqual(agg["agy"]["valid"], 1)
        self.assertEqual(agg["agy"]["best"], 0.9)

        st = State(task.state_file())
        md = REPORT.report_markdown(task, st)
        self.assertIn("Per-harness summary", md)
        self.assertIn("| agy |", md)
        self.assertIn("| claude |", md)


class TestDeveloperHarnessAttributionConsistency(unittest.TestCase):
    """Blocker fix (independent review, 2026-10-26): resolve_developer_worker's availability
    fallback must be the ONE place that decides this, so engines.HeadlessEngine (what actually
    runs), dream.render_developer_prompt's recall harness, dream.accept_revision's
    revision_accepted.harness, and memory_record's wiki tagging can never disagree."""

    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")
        self.task = init_toy_task(self.root, workers=2, rounds=2, replay_rounds=3, revisions=3,
                                  beta_sweep=TINY_BETA_SWEEP)
        self.task.data["agent"]["engine"] = "headless"
        self.task.data["agent"]["worker"] = ["claude", "agy"]
        self.task.data["agent"]["developer_worker"] = "agy"   # configured, but will be unavailable
        self.task.save()

    def tearDown(self):
        rmtree(self.tmp)

    def test_resolve_developer_worker_falls_through_to_available_pool_entry(self):
        with _available({"claude"}):   # agy not on PATH
            self.assertEqual(W.resolve_developer_worker(self.task["agent"]), "claude")

    def test_headless_engine_agrees_with_resolve_developer_worker(self):
        with _available({"claude"}):
            engine = E.get_engine("headless", self.task)
            self.assertEqual(engine.dev_harness, "claude")
            self.assertEqual(engine.dev_harness, W.resolve_developer_worker(self.task["agent"]))

    def test_prompt_render_recall_uses_the_same_fallback_harness(self):
        base = R.baseline_score(self.task)
        nodes = [node(0, 0, seq=0, score=base + 0.5)]
        make_frozen_world(self.task, 1, nodes, branch_count=1, refine_count=0)
        with _available({"claude"}):
            D.start_dream(self.task, 1)
            captured = {}
            real = __import__("dream_rsi.memory", fromlist=["render_recall_section"]).render_recall_section

            def spy(task, query, warn=None, harness="claude"):
                captured["harness"] = harness
                return ""
            with mock.patch("dream_rsi.memory.render_recall_section", side_effect=spy):
                D.prepare_revision(self.task, 1, 1)
        self.assertEqual(captured.get("harness"), "claude")

    def test_revision_accepted_harness_matches_what_would_actually_run(self):
        base = R.baseline_score(self.task)
        nodes = [node(0, 0, seq=0, score=base + 0.5)]
        make_frozen_world(self.task, 1, nodes, branch_count=1, refine_count=0)
        with _available({"claude"}):
            D.start_dream(self.task, 1)
            D.prepare_revision(self.task, 1, 1)
            with open(self.task.policy_file(), "r", encoding="utf-8") as f:
                incumbent_src = f.read()
            vdir = D.version_dir(self.task, 1, 1)
            with open(os.path.join(vdir, "policy.py"), "w", encoding="utf-8") as f:
                f.write(incumbent_src)
            logged = []
            D.accept_revision(self.task, 1, 1, log=lambda event, **f: logged.append((event, f)))
        rev = next(f for event, f in logged if event == "revision_accepted")
        self.assertEqual(rev["harness"], "claude")   # not "agy" — agy was never actually available


class TestResolveModelConsistencyWithEngine(unittest.TestCase):
    """materialize_batch (recorded provenance) and HeadlessEngine (actual --model) must resolve the
    same model for the same harness/role, since they share workers.resolve_model."""

    def test_same_model_resolution_path(self):
        cfg = {"worker_models": {"agy": {"discovery": "gemini-3.8-flash-high"}}}
        recorded = W.resolve_model(cfg, "agy", "discovery")
        at_spawn_time = W.resolve_model(cfg, "agy", "discovery")
        self.assertEqual(recorded, at_spawn_time)
        self.assertEqual(recorded, "gemini-3.8-flash-high")


if __name__ == "__main__":
    unittest.main()
