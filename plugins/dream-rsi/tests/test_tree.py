"""Unit tests for dream_rsi.tree (SPEC S4)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from dream_rsi.tree import (
    DiscoveryTree, Grid, Node, TreeError, cell_id, parse_cell, atomic_write_json, read_json,
)


def make_node(branch, attempt, parent_id=None, seq=0, round_=1, score=None, fail_class="ok",
             evaluated=True, valid=True):
    return Node(id=cell_id(branch, attempt), branch=branch, attempt=attempt, parent_id=parent_id,
                seq=seq, round=round_, score=score, raw_score=score, valid=valid, evaluated=evaluated,
                fail_class=fail_class)


class TestCellId(unittest.TestCase):
    def test_cell_id_format(self):
        self.assertEqual(cell_id(0, 0), "b00a00")
        self.assertEqual(cell_id(3, 12), "b03a12")
        self.assertEqual(cell_id("7", "9"), "b07a09")

    def test_parse_cell_roundtrip(self):
        for b, a in [(0, 0), (5, 3), (12, 34)]:
            self.assertEqual(parse_cell(cell_id(b, a)), (b, a))

    def test_parse_cell_rejects_bad_ids(self):
        for bad in ["", "x", "b00a0", "c00a00", "b00x00", "b0a00", None, 123]:
            with self.assertRaises(TreeError):
                parse_cell(bad)


class TestNodeFromDict(unittest.TestCase):
    def _base(self, **over):
        d = {"id": "b00a00", "branch": 0, "attempt": 0, "parent_id": None, "seq": 0, "round": 1,
             "score": None, "fail_class": "ok"}
        d.update(over)
        return d

    def test_roundtrip(self):
        n = Node.from_dict(self._base(score=1.5))
        self.assertEqual(n.score, 1.5)
        self.assertEqual(n.to_dict()["id"], "b00a00")

    def test_non_finite_score_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(TreeError):
                Node.from_dict(self._base(score=bad))

    def test_unknown_fail_class_rejected(self):
        with self.assertRaises(TreeError):
            Node.from_dict(self._base(fail_class="not_a_real_class"))

    def test_id_branch_attempt_mismatch_rejected(self):
        with self.assertRaises(TreeError):
            Node.from_dict(self._base(id="b00a00", branch=1, attempt=0))
        with self.assertRaises(TreeError):
            Node.from_dict(self._base(id="b00a00", branch=0, attempt=1))

    def test_unknown_keys_are_ignored(self):
        d = self._base(some_future_field="ignored")
        n = Node.from_dict(d)
        self.assertEqual(n.id, "b00a00")

    def test_harness_defaults_to_claude_for_old_tree_json(self):
        # contribution record (1.5.0): a tree.json written before this field existed must still load.
        n = Node.from_dict(self._base())
        self.assertEqual(n.harness, "claude")
        self.assertIsNone(n.harness_model)

    def test_harness_roundtrips(self):
        n = Node.from_dict(self._base(harness="agy", harness_model="gemini-3.8-flash-high"))
        self.assertEqual(n.harness, "agy")
        self.assertEqual(n.harness_model, "gemini-3.8-flash-high")
        self.assertEqual(n.to_dict()["harness"], "agy")


class TestDiscoveryTreeStructure(unittest.TestCase):
    def test_root_must_have_null_parent(self):
        bad = Node(id="b00a00", branch=0, attempt=0, parent_id="b00a99", seq=0, round=1)
        with self.assertRaises(TreeError):
            DiscoveryTree(1, Grid(2, 2), [bad])

    def test_child_parent_must_be_recorded(self):
        child = Node(id="b00a01", branch=0, attempt=1, parent_id="b00a00", seq=0, round=1)
        with self.assertRaises(TreeError):
            DiscoveryTree(1, Grid(2, 2), [child])   # parent b00a00 missing

    def test_child_parent_id_must_match_expected_chain(self):
        root = make_node(0, 0, seq=0)
        child = Node(id="b00a01", branch=0, attempt=1, parent_id="b00a00-wrong", seq=1, round=1)
        with self.assertRaises(TreeError):
            DiscoveryTree(1, Grid(2, 2), [root, child])

    def test_construction_order_independent_when_all_present(self):
        root = make_node(0, 0, seq=0)
        child = make_node(0, 1, parent_id="b00a00", seq=1)
        # children-before-parents in the input list is fine: _check() runs after all adds.
        tree = DiscoveryTree(1, Grid(2, 2), [child, root])
        self.assertEqual(tree.ids(), ["b00a00", "b00a01"])   # nodes() sorts by seq

    def test_duplicate_node_id_rejected(self):
        root = make_node(0, 0, seq=0)
        dup = make_node(0, 0, seq=1)
        with self.assertRaises(TreeError):
            DiscoveryTree(1, Grid(2, 2), [root, dup])

    def test_add_after_construction_checks_parent_by_default(self):
        tree = DiscoveryTree(1, Grid(2, 2), [make_node(0, 0, seq=0)])
        with self.assertRaises(TreeError):
            tree.add(Node(id="b00a02", branch=0, attempt=2, parent_id="b00a01", seq=1, round=1))
        # attempt 1's parent (b00a00) *is* recorded, so this succeeds.
        tree.add(make_node(0, 1, parent_id="b00a00", seq=1))
        self.assertIn("b00a01", tree)

    def test_add_duplicate_after_construction_rejected(self):
        tree = DiscoveryTree(1, Grid(2, 2), [make_node(0, 0, seq=0)])
        with self.assertRaises(TreeError):
            tree.add(make_node(0, 0, seq=5))


class TestDiscoveryTreeQueries(unittest.TestCase):
    def setUp(self):
        nodes = [
            make_node(0, 0, seq=0, score=1.0),
            make_node(0, 1, parent_id="b00a00", seq=1, score=2.0),
            make_node(1, 0, seq=2, score=2.0),   # tie with b00a01
            make_node(2, 0, seq=3, score=None, evaluated=False, valid=False, fail_class="no_artifact"),
        ]
        self.tree = DiscoveryTree(1, Grid(3, 2), nodes)

    def test_len_and_contains(self):
        self.assertEqual(len(self.tree), 4)
        self.assertIn("b00a00", self.tree)
        self.assertNotIn("b09a00", self.tree)

    def test_get_missing_returns_none(self):
        self.assertIsNone(self.tree.get("b09a00"))

    def test_nodes_sorted_by_seq(self):
        self.assertEqual([n.seq for n in self.tree.nodes()], [0, 1, 2, 3])

    def test_next_seq(self):
        self.assertEqual(self.tree.next_seq(), 4)

    def test_branches(self):
        self.assertEqual(self.tree.branches(), [0, 1, 2])

    def test_depth(self):
        self.assertEqual(self.tree.depth(0), 2)
        self.assertEqual(self.tree.depth(1), 1)
        self.assertEqual(self.tree.depth(9), 0)   # unopened branch

    def test_child_of(self):
        child = self.tree.child_of("b00a00")
        self.assertIsNotNone(child)
        self.assertEqual(child.id, "b00a01")
        self.assertIsNone(self.tree.child_of("b00a01"))   # no b00a02 recorded
        self.assertIsNone(self.tree.child_of("b02a00"))

    def test_best(self):
        self.assertEqual(self.tree.best(), 2.0)

    def test_best_node_ties_favor_earliest_seq(self):
        # b00a01 (seq=1) and b01a00 (seq=2) tie at score=2.0; key is (score, -seq), so the
        # max() picks the entry with the *smallest* seq among ties.
        bn = self.tree.best_node()
        self.assertEqual(bn.id, "b00a01")
        self.assertEqual(bn.seq, 1)

    def test_best_of_empty_tree_is_none(self):
        empty = DiscoveryTree(1, Grid(1, 1), [])
        self.assertIsNone(empty.best())
        self.assertIsNone(empty.best_node())


class TestPersistence(unittest.TestCase):
    def test_to_dict_from_dict_roundtrip(self):
        nodes = [make_node(0, 0, seq=0, score=1.5), make_node(1, 0, seq=1, score=None, evaluated=False,
                                                               valid=False, fail_class="no_artifact")]
        tree = DiscoveryTree(2, Grid(2, 3, reason="r"), nodes, meta={"k": "v"})
        d = tree.to_dict()
        self.assertEqual(d["schema"], 1)
        self.assertEqual(d["iteration"], 2)
        self.assertEqual(d["meta"], {"k": "v"})

        back = DiscoveryTree.from_dict(d)
        self.assertEqual(back.iteration, 2)
        self.assertEqual(back.grid.branch_count, 2)
        self.assertEqual(back.grid.refine_count, 3)
        self.assertEqual(back.ids(), tree.ids())
        self.assertEqual(back.best(), tree.best())

    def test_from_dict_rejects_wrong_schema(self):
        with self.assertRaises(TreeError):
            DiscoveryTree.from_dict({"schema": 999, "nodes": []})
        with self.assertRaises(TreeError):
            DiscoveryTree.from_dict("not a dict")

    def test_save_and_load_file_roundtrip(self):
        tree = DiscoveryTree(1, Grid(1, 1), [make_node(0, 0, seq=0, score=3.0)])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "tree.json")
            tree.save(path)
            self.assertTrue(os.path.isfile(path))
            loaded = DiscoveryTree.load(path)
            self.assertEqual(loaded.ids(), tree.ids())
            self.assertEqual(loaded.best(), 3.0)
            # written atomically, valid pretty JSON, no leftover temp files
            self.assertEqual(sorted(os.listdir(os.path.dirname(path))), ["tree.json"])

    def test_atomic_write_json_and_read_json_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.json")
            atomic_write_json(path, {"a": 1})
            self.assertEqual(read_json(path), {"a": 1})
            with open(path) as f:
                text = f.read()
            self.assertEqual(json.loads(text), {"a": 1})
            self.assertTrue(text.endswith("\n"))

    def test_read_json_missing_file_returns_default(self):
        self.assertIsNone(read_json("/no/such/path/at/all.json"))
        self.assertEqual(read_json("/no/such/path/at/all.json", default=[]), [])


if __name__ == "__main__":
    unittest.main()
