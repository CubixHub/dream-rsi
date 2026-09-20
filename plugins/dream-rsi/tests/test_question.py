"""Unit tests for dream_rsi.question (SPEC S5: the Question/PolicyView facade)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from dream_rsi.question import (
    Question, IllegalBatch, NeedExecution, PolicyNondeterministic, PolicyView, CellMeta,
)
from dream_rsi.tree import DiscoveryTree, Grid, Node, cell_id


def node(branch, attempt, parent_id=None, seq=0, score=None, fail_class="ok", metrics=None, tags=None):
    return Node(id=cell_id(branch, attempt), branch=branch, attempt=attempt, parent_id=parent_id,
                seq=seq, round=seq + 1, score=score, raw_score=score, valid=(score is not None),
                evaluated=(score is not None or fail_class != "ok"), fail_class=fail_class,
                metrics=metrics or {}, tags=tags or [])


class TestRevealRule(unittest.TestCase):
    def setUp(self):
        nodes = [
            node(0, 0, seq=0, score=1.0),
            node(0, 1, parent_id="b00a00", seq=1, score=1.5),
            node(1, 0, seq=2, score=0.5),
        ]
        self.tree = DiscoveryTree(1, Grid(2, 2), nodes)   # branch_count=2, refine_count=2

    def test_root_reveals_attempt_zero_when_recorded(self):
        q = Question(self.tree, "replay", workers=2, round_limit=10)
        out = q.probe_batch(["b00a00"])
        self.assertEqual([o.cell_id for o in out], ["b00a00"])
        self.assertEqual(out[0].score, 1.0)
        self.assertEqual(q.rounds_used, 1)

    def test_frontier_reveals_next_recorded_attempt(self):
        q = Question(self.tree, "replay", workers=2, round_limit=10)
        q.probe_batch(["b00a00"])
        legal = q.legal_actions()
        self.assertIn("b00a01", legal)   # frontier of branch 0
        out = q.probe_batch(["b00a01"])
        self.assertEqual([o.cell_id for o in out], ["b00a01"])
        self.assertEqual(out[0].score, 1.5)

    def test_missing_continuation_reveals_nothing_and_exhausts_branch(self):
        q = Question(self.tree, "replay", workers=2, round_limit=10)
        q.probe_batch(["b00a00"])
        q.probe_batch(["b00a01"])
        before_rounds = q.rounds_used
        # attempt 2 is legal (depth=2 <= refine_count=2) but was never recorded.
        legal = q.legal_actions()
        self.assertIn("b00a02", legal)
        out = q.probe_batch(["b00a02"])
        self.assertEqual(out, [])                       # nothing revealed
        self.assertEqual(q.rounds_used, before_rounds + 1)   # but it still counts as a round
        # branch 0 is now exhausted: no longer offered as a frontier action.
        legal_after = q.legal_actions()
        self.assertNotIn("b00a02", legal_after)
        self.assertNotIn("b00a01", legal_after)
        self.assertEqual(q.opened_branches(), [0])

    def test_empty_batch_does_not_advance_rounds(self):
        q = Question(self.tree, "replay", workers=2, round_limit=10)
        self.assertEqual(q.probe_batch([]), [])
        self.assertEqual(q.rounds_used, 0)
        self.assertEqual(q.batches(), [])

    def test_observed_only_contains_revealed_prefix(self):
        q = Question(self.tree, "replay", workers=2, round_limit=10)
        self.assertEqual(q.observed(), {})
        q.probe_batch(["b00a00"])
        obs = q.observed()
        self.assertEqual(list(obs.keys()), ["b00a00"])
        self.assertNotIn("b00a01", obs)   # not yet revealed, even though it exists in the tree


class TestLegalityHelpers(unittest.TestCase):
    def setUp(self):
        nodes = [node(0, 0, seq=0, score=1.0), node(1, 0, seq=1, score=2.0)]
        self.tree = DiscoveryTree(1, Grid(3, 1), nodes)   # branch_count=3 (branch 2 unopened)

    def test_legal_roots_excludes_opened_and_exhausted(self):
        q = Question(self.tree, "replay", workers=3, round_limit=10)
        self.assertEqual(q.legal_roots(), ["b00a00", "b01a00", "b02a00"])
        q.probe_batch(["b00a00"])
        self.assertEqual(q.legal_roots(), ["b01a00", "b02a00"])

    def test_legal_actions_is_roots_plus_one_frontier_per_opened_branch(self):
        q = Question(self.tree, "replay", workers=3, round_limit=10)
        q.probe_batch(["b00a00"])
        acts = q.legal_actions()
        self.assertIn("b00a01", acts)     # frontier of opened branch 0 (refine_count=1)
        self.assertIn("b01a00", acts)     # unopened root
        self.assertIn("b02a00", acts)     # unopened root
        self.assertEqual(q.opened_branches(), [0])

    def test_illegal_batch_on_duplicate(self):
        q = Question(self.tree, "replay", workers=3, round_limit=10)
        with self.assertRaises(IllegalBatch):
            q.probe_batch(["b00a00", "b00a00"])

    def test_illegal_batch_exceeds_max_parallelism(self):
        q = Question(self.tree, "replay", workers=1, round_limit=10)
        with self.assertRaises(IllegalBatch):
            q.probe_batch(["b00a00", "b01a00"])

    def test_illegal_batch_on_non_legal_cell(self):
        q = Question(self.tree, "replay", workers=3, round_limit=10)
        with self.assertRaises(IllegalBatch):
            q.probe_batch(["b09a00"])   # branch does not exist in the grid

    def test_illegal_batch_on_round_limit(self):
        q = Question(self.tree, "replay", workers=3, round_limit=1)
        q.probe_batch(["b00a00"])
        self.assertEqual(q.rounds_used, 1)
        with self.assertRaises(IllegalBatch):
            q.probe_batch(["b01a00"])


class TestPrefixVisibility(unittest.TestCase):
    def test_policy_view_cannot_reach_the_tree(self):
        tree = DiscoveryTree(1, Grid(1, 1), [node(0, 0, seq=0, score=1.0)])
        q = Question(tree, "replay", workers=1, round_limit=5)
        view = q.view
        self.assertIsInstance(view, PolicyView)
        with self.assertRaises(AttributeError):
            view._tree  # noqa: B018 - only Question objects carry the tree; PolicyView does not
        with self.assertRaises(AttributeError):
            view.some_attr = 1   # read-only view

    def test_view_mirrors_the_observation_decision_surface(self):
        tree = DiscoveryTree(1, Grid(2, 1), [node(0, 0, seq=0, score=1.0), node(1, 0, seq=1, score=2.0)])
        q = Question(tree, "replay", workers=2, round_limit=5, baseline_score=0.0)
        view = q.view
        self.assertEqual(view.legal_roots(), q.legal_roots())
        view.probe_batch(["b00a00"])
        self.assertEqual(list(view.observed().keys()), ["b00a00"])
        self.assertEqual(view.best_so_far, 1.0)
        self.assertEqual(view.max_parallelism, 2)
        self.assertEqual(view.round_limit, 5)
        self.assertEqual(view.rounds_used, 1)
        self.assertEqual(view.budget_spent, 1)


class TestOnlineStepper(unittest.TestCase):
    def setUp(self):
        self.nodes = [node(0, 0, seq=0, score=1.0), node(1, 0, seq=1, score=2.0)]
        self.tree = DiscoveryTree(1, Grid(2, 1), self.nodes)

    def test_need_execution_for_unrecorded_batch(self):
        q = Question(self.tree, "online", workers=2, round_limit=5, executed_batches=[])
        with self.assertRaises(NeedExecution) as ctx:
            q.probe_batch(["b00a00", "b01a00"])
        self.assertEqual(ctx.exception.batch, ["b00a00", "b01a00"])
        self.assertEqual(ctx.exception.round_index, 0)
        self.assertEqual(q.rounds_used, 0)   # unexecuted attempt does not advance the round counter

    def test_replays_recorded_batches_then_needs_execution_for_the_next(self):
        q = Question(self.tree, "online", workers=2, round_limit=5,
                     executed_batches=[["b00a00", "b01a00"]])
        out = q.probe_batch(["b00a00", "b01a00"])
        self.assertEqual(sorted(o.cell_id for o in out), ["b00a00", "b01a00"])
        self.assertEqual(q.rounds_used, 1)
        with self.assertRaises(NeedExecution) as ctx:
            q.probe_batch(["b00a01"])   # legal frontier, but nothing recorded for round 2
        self.assertEqual(ctx.exception.round_index, 1)

    def test_nondeterministic_on_batch_mismatch(self):
        q = Question(self.tree, "online", workers=2, round_limit=5,
                     executed_batches=[["b00a00"]])
        with self.assertRaises(PolicyNondeterministic):
            q.probe_batch(["b01a00"])   # legal, but does not match the recorded round-0 batch

    def test_nondeterministic_when_recorded_cell_missing_from_tree(self):
        sparse_tree = DiscoveryTree(1, Grid(2, 1), [])   # nothing recorded at all
        q = Question(sparse_tree, "online", workers=1, round_limit=5,
                     executed_batches=[["b00a00"]])
        with self.assertRaises(PolicyNondeterministic):
            q.probe_batch(["b00a00"])   # matches the recorded batch, but the node itself is gone


class TestDeltasAndMetrics(unittest.TestCase):
    def test_delta_vs_parent_and_baseline(self):
        nodes = [node(0, 0, seq=0, score=2.0), node(0, 1, parent_id="b00a00", seq=1, score=3.0)]
        tree = DiscoveryTree(1, Grid(1, 2), nodes)
        q = Question(tree, "replay", workers=2, round_limit=5, baseline_score=1.0)
        root_obs, = q.probe_batch(["b00a00"])
        self.assertEqual(root_obs.delta_vs_baseline, 1.0)   # 2.0 - 1.0
        self.assertEqual(root_obs.delta_vs_parent, 1.0)     # no parent -> compared to baseline
        child_obs, = q.probe_batch(["b00a01"])
        self.assertEqual(child_obs.delta_vs_baseline, 2.0)  # 3.0 - 1.0
        self.assertEqual(child_obs.delta_vs_parent, 1.0)    # 3.0 - 2.0 (parent's score)

    def test_deltas_are_none_without_score_or_baseline(self):
        nodes = [node(0, 0, seq=0, score=None, fail_class="runtime")]
        tree = DiscoveryTree(1, Grid(1, 0), nodes)
        q = Question(tree, "replay", workers=1, round_limit=5, baseline_score=1.0)
        obs, = q.probe_batch(["b00a00"])
        self.assertIsNone(obs.delta_vs_baseline)
        self.assertIsNone(obs.delta_vs_parent)

        nodes2 = [node(0, 0, seq=0, score=5.0)]
        tree2 = DiscoveryTree(1, Grid(1, 0), nodes2)
        q2 = Question(tree2, "replay", workers=1, round_limit=5, baseline_score=None)
        obs2, = q2.probe_batch(["b00a00"])
        self.assertIsNone(obs2.delta_vs_baseline)

    def test_n_valid_n_total_from_metrics(self):
        nodes = [
            node(0, 0, seq=0, score=1.0, metrics={"n_valid": 3, "n_total": 5}),
            node(1, 0, seq=1, score=1.0, metrics={}),
            node(2, 0, seq=2, score=1.0, metrics={"n_valid": "not-a-number"}),
        ]
        tree = DiscoveryTree(1, Grid(3, 0), nodes)
        q = Question(tree, "replay", workers=3, round_limit=5)
        o0, o1, o2 = q.probe_batch(["b00a00", "b01a00", "b02a00"])
        self.assertEqual((o0.n_valid, o0.n_total), (3, 5))
        self.assertEqual((o1.n_valid, o1.n_total), (None, None))
        self.assertIsNone(o2.n_valid)


class TestMeta(unittest.TestCase):
    def test_direction_tags_and_remaining_depth_before_reveal(self):
        tree = DiscoveryTree(1, Grid(2, 3), [])
        q = Question(tree, "replay", workers=2, round_limit=5, directions=["go left"])
        m = q.meta("b00a00")
        self.assertIsInstance(m, CellMeta)
        self.assertEqual(m.branch, 0)
        self.assertEqual(m.attempt, 0)
        self.assertIsNone(m.parent_id)
        self.assertIsNone(m.seq)                    # not revealed yet
        self.assertEqual(m.tags, ("go left",))
        self.assertEqual(m.remaining_depth, 3)       # refine_count - attempt

        m1 = q.meta("b01a00")                        # branch 1 has no direction hint
        self.assertEqual(m1.tags, ())

    def test_meta_after_reveal_merges_node_tags_and_sets_seq(self):
        nodes = [node(0, 0, seq=0, score=1.0, tags=["retry"])]
        tree = DiscoveryTree(1, Grid(1, 2), nodes)
        q = Question(tree, "replay", workers=1, round_limit=5, directions=["go left"])
        q.probe_batch(["b00a00"])
        m = q.meta("b00a00")
        self.assertEqual(m.seq, 0)
        self.assertEqual(m.tags, ("go left", "retry"))

        m2 = q.meta("b00a01")
        self.assertEqual(m2.parent_id, "b00a00")
        self.assertEqual(m2.attempt, 1)


if __name__ == "__main__":
    unittest.main()
