"""DAG/records integrity for discovery_rsi (paper Section 3.1, Appendix A.1-A.2)."""
import os
import shutil
import tempfile
import unittest

from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore, HypothesisNode, Contribution, RecordError


def _make_task(rounds=1, fanout=1):
    root = tempfile.mkdtemp(prefix="discoveryrsi-rec-")
    run_dir = os.path.join(root, ".discovery-rsi")
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "question.md"), "w") as f:
        f.write("a test question\n")
    import json
    with open(os.path.join(run_dir, "task.json"), "w") as f:
        json.dump({"name": "t", "agent": {"worker": "mock"}, "rounds": rounds, "fanout": fanout}, f)
    return Task.load(run_dir), root


def _node(nid, parents=(), op="generate", claim="c", plan="p"):
    return HypothesisNode(id=nid, claim=claim, investigation_plan=plan,
                          decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                          parents=list(parents), operation=op)


class TestRecords(unittest.TestCase):
    def setUp(self):
        self.task, self.root = _make_task()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.store = RecordStore(self.task)

    def test_add_node_and_roundtrip(self):
        self.store.add_node(_node("h1"))
        store2 = RecordStore(self.task)   # fresh instance reads the same jsonl back
        self.assertIn("h1", store2.nodes())
        self.assertEqual(store2.get_node("h1").claim, "c")

    def test_unknown_parent_rejected(self):
        with self.assertRaises(RecordError):
            self.store.add_node(_node("h2", parents=["nope"], op="evolve"))

    def test_duplicate_id_rejected(self):
        self.store.add_node(_node("h1"))
        with self.assertRaises(RecordError):
            self.store.add_node(_node("h1"))

    def test_ancestry_dag(self):
        self.store.add_node(_node("h1"))
        self.store.add_node(_node("h2", parents=["h1"], op="evolve"))
        self.store.add_node(_node("h3", parents=["h2"], op="evolve"))
        self.assertEqual(set(self.store.ancestors("h3")), {"h1", "h2"})
        fam = self.store.local_family("h3")
        self.assertEqual(fam, {"h1", "h2", "h3"})

    def test_shared_evidence_is_not_parentage(self):
        self.store.add_node(_node("h1", claim="c1"))
        n2 = _node("h2", claim="c2")
        n2.evidence = ["h1"]     # references h1 as a source, not as a parent
        self.store.add_node(n2)
        self.assertEqual(self.store.get_node("h2").parents, [])
        self.assertNotIn("h1", self.store.ancestors("h2"))

    def test_content_hash_present_and_stable_shape(self):
        n = self.store.add_node(_node("h1"))
        rows = []
        with open(self.task.nodes_file()) as f:
            import json
            rows = [json.loads(l) for l in f]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["content_hash"])

    def test_contribution_requires_known_node(self):
        with self.assertRaises(RecordError):
            self.store.add_contribution(Contribution(id="c1", node_id="missing", history_id="x",
                                                      role="lead", contribution_type="coordination_decision"))


if __name__ == "__main__":
    unittest.main()
