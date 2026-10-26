"""Harness replay: diagnosis, propose/apply_patches, and matched-dev-eval acceptance
(paper Section 3.4, Appendix A.4) -- incumbent stays eligible; a candidate must actually win."""
import json
import os
import shutil
import tempfile
import unittest

from discovery_rsi import harness as H
from discovery_rsi import roles as R
from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore, HypothesisNode, Contribution, Assessment


def _make_task(name="t"):
    root = tempfile.mkdtemp(prefix="discoveryrsi-harness-")
    run_dir = os.path.join(root, ".discovery-rsi")
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "question.md"), "w") as f:
        f.write("q\n")
    with open(os.path.join(run_dir, "task.json"), "w") as f:
        json.dump({"name": name, "agent": {"worker": "mock"}}, f)
    return Task.load(run_dir), root


def _node(nid, claim=None):
    return HypothesisNode(id=nid, claim=claim or f"claim-{nid}", investigation_plan="p",
                          decision_criteria={"support": "s", "weaken": "w", "unclear": "u"})


def _seed_one_strong_hypothesis(task):
    """A run with one well-rated, well-credited hypothesis -- high mean_hypothesis_weight."""
    store = RecordStore(task)
    store.add_node(_node("hA"))
    store.add_node(_node("hB", claim="weaker"))
    store.add_contribution(Contribution(id="c1", node_id="hA", history_id="hist-a", role="generation",
                                        contribution_type="proposal"))
    store.add_contribution(Contribution(id="c2", node_id="hB", history_id="hist-b", role="generation",
                                        contribution_type="proposal"))
    store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="crit1",
                                    subject_a="hA", subject_b="hB", outcome="a"))
    return task


def _seed_empty_run(task):
    RecordStore(task)   # just ensures records/ exists; no nodes -> mean weight 0
    return task


def _no_op_log(event, **f):
    pass


class TestDiagnose(unittest.TestCase):
    def test_diagnose_flags_invalid_outputs_and_duplicates(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        store.add_node(_node("h1", claim="same"))
        store.add_node(_node("h2", claim="same"))   # duplicate -> repeated exploration signal
        events = [{"event": "role_output_invalid", "role": "critique"},
                  {"event": "role_output_invalid", "role": "critique"},
                  {"event": "round_recorded", "cycle": 0, "round": 0, "hypotheses_produced": 1, "fanout": 3}]
        d = H.diagnose(task, store, events)
        self.assertEqual(d.repeated_exploration, 1)
        self.assertEqual(d.failed_role_output.get("critique"), 2)
        self.assertEqual(d.premature_closure_rounds, 1)
        self.assertNotIn("no failure", d.summary)


class TestApplyPatches(unittest.TestCase):
    def test_apply_patches_creates_new_version_with_lineage(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        H.ensure_v0_recorded(task)
        v1 = H.apply_patches(task, {"patches": [{"role": "critique", "mode": "append", "text": "EXTRA RULE X"}],
                                    "rationale": "test"})
        self.assertEqual(v1, 1)
        with open(os.path.join(H.harness_dir(task, 1), "role_critique.md")) as f:
            self.assertIn("EXTRA RULE X", f.read())
        # incumbent (v0) must be untouched
        with open(os.path.join(H.harness_dir(task, 0), "role_critique.md")) as f:
            self.assertNotIn("EXTRA RULE X", f.read())
        lineage = json.load(open(task.path("harness", "lineage.json")))
        self.assertEqual(lineage["v001"]["parent"], "v000")


class TestAcceptance(unittest.TestCase):
    def setUp(self):
        self.task, self.root = _make_task()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        H.ensure_v0_recorded(self.task)

    def test_candidate_that_wins_is_accepted(self):
        def fake_run_research(prompts_dir, sub_root, questions, rounds):
            sub_task, sub_root2 = _make_task(name=os.path.basename(sub_root))
            if "candidate" in sub_root:
                return _seed_one_strong_hypothesis(sub_task)
            return _seed_empty_run(sub_task)
        v1 = H.apply_patches(self.task, {"patches": [], "rationale": "test"})
        verdict = H.accept(self.task, v1, fake_run_research, _no_op_log)
        self.assertTrue(verdict["accepted"])
        self.assertEqual(H.current_version(self.task), v1)

    def test_candidate_that_does_not_win_keeps_incumbent(self):
        def fake_run_research(prompts_dir, sub_root, questions, rounds):
            sub_task, sub_root2 = _make_task(name=os.path.basename(sub_root))
            if "candidate" in sub_root:
                return _seed_empty_run(sub_task)
            return _seed_one_strong_hypothesis(sub_task)
        v1 = H.apply_patches(self.task, {"patches": [], "rationale": "test"})
        verdict = H.accept(self.task, v1, fake_run_research, _no_op_log)
        self.assertFalse(verdict["accepted"])
        self.assertEqual(H.current_version(self.task), H.INCUMBENT_VERSION)

    def test_tie_keeps_incumbent(self):
        def fake_run_research(prompts_dir, sub_root, questions, rounds):
            sub_task, sub_root2 = _make_task(name=os.path.basename(sub_root))
            return _seed_empty_run(sub_task)   # identical (empty) metrics on both sides
        v1 = H.apply_patches(self.task, {"patches": [], "rationale": "test"})
        verdict = H.accept(self.task, v1, fake_run_research, _no_op_log)
        self.assertFalse(verdict["accepted"])
        self.assertEqual(H.current_version(self.task), H.INCUMBENT_VERSION)


if __name__ == "__main__":
    unittest.main()
