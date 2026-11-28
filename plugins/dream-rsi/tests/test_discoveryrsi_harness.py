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

    def test_replace_section_matches_whole_line_not_substring(self):
        # 2026-10-26 review, Blocker 2: role_critique.md has "## Hypothesis A" and
        # "## Hypothesis B"; a patch targeting "Hypothesis" must not match either (substring) --
        # it has no exact "## Hypothesis" heading, so it must fall back to appending, not destroy
        # "## Hypothesis A"'s body.
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        H.ensure_v0_recorded(task)
        with open(os.path.join(H.incumbent_prompts_dir(), "role_critique.md")) as f:
            incumbent_text = f.read()
        self.assertIn("## Hypothesis A", incumbent_text)
        self.assertIn("$hypothesis_a", incumbent_text)
        v1 = H.apply_patches(task, {
            "patches": [{"role": "critique", "mode": "replace_section", "section": "Hypothesis",
                        "text": "INJECTED TEXT"}],
            "rationale": "test"})
        self.assertIsNotNone(v1, "a non-destructive patch must not be rejected")
        with open(os.path.join(H.harness_dir(task, v1), "role_critique.md")) as f:
            patched = f.read()
        self.assertIn("## Hypothesis A", patched)
        self.assertIn("$hypothesis_a", patched)
        self.assertIn("## Hypothesis B", patched)
        self.assertIn("$hypothesis_b", patched)
        self.assertIn("INJECTED TEXT", patched)   # the patch still landed (as an append)

    def test_replace_section_exact_heading_match_replaces_only_that_section(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        H.ensure_v0_recorded(task)
        v1 = H.apply_patches(task, {
            "patches": [{"role": "progress", "mode": "replace_section", "section": "Predecessor(s)",
                        "text": "REPLACED PREDECESSOR TEXT\n$parents_detail"}],
            "rationale": "test"})
        self.assertIsNotNone(v1, "replacement text that keeps the required placeholder must be accepted")
        with open(os.path.join(H.harness_dir(task, v1), "role_progress.md")) as f:
            patched = f.read()
        self.assertIn("REPLACED PREDECESSOR TEXT", patched)
        self.assertIn("$parents_detail", patched)   # the placeholder under that heading survives
        self.assertIn("$revision_detail", patched)  # a later section's placeholder is untouched
        self.assertIn("## Revision under assessment", patched)  # the next heading itself is untouched

    def test_patch_that_deletes_a_required_placeholder_is_rejected(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        H.ensure_v0_recorded(task)
        v1 = H.apply_patches(task, {
            "patches": [{"role": "critique", "mode": "replace_section", "section": "Hypothesis A",
                        "text": "no placeholder here at all"}],
            "rationale": "test"})
        self.assertIsNone(v1, "a patch that drops $hypothesis_a must be rejected, not accepted")
        self.assertFalse(os.path.isdir(H.harness_dir(task, 1)), "a rejected candidate must not be created on disk")
        lineage = json.load(open(task.path("harness", "lineage.json")))
        self.assertTrue(lineage["v001"]["rejected"])
        self.assertIn("hypothesis_a", lineage["v001"]["reason"])

    def test_template_guard_rejection_does_not_get_overwritten_by_a_later_proposal(self):
        """A template-integrity-guard rejection never touches ``current.json`` (unlike a dev-eval
        rejection it doesn't even reach dev-eval), so a naive ``current_version() + 1`` would
        recompute the SAME version number next cycle and silently overwrite v001's rejection
        record with a fresh (possibly valid) lineage entry -- destroying the paper's "earlier
        designs kept" guarantee even though no ``HarnessError`` is raised (the directory was
        already removed). The next proposal must get a genuinely new version number instead."""
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        H.ensure_v0_recorded(task)
        v1 = H.apply_patches(task, {
            "patches": [{"role": "critique", "mode": "replace_section", "section": "Hypothesis A",
                        "text": "no placeholder here at all"}],
            "rationale": "bad patch"})
        self.assertIsNone(v1)
        lineage_after_reject = json.load(open(task.path("harness", "lineage.json")))
        self.assertTrue(lineage_after_reject["v001"]["rejected"])

        v2 = H.apply_patches(task, {"patches": [{"role": "critique", "mode": "append", "text": "GOOD PATCH"}],
                                    "rationale": "good patch"})
        self.assertEqual(v2, 2, "must not recompute the already-rejected v001")
        with open(os.path.join(H.harness_dir(task, 2), "role_critique.md")) as f:
            self.assertIn("GOOD PATCH", f.read())
        lineage_final = json.load(open(task.path("harness", "lineage.json")))
        self.assertTrue(lineage_final["v001"]["rejected"], "v001's rejection record must survive, not be overwritten")
        self.assertIn("hypothesis_a", lineage_final["v001"]["reason"])
        self.assertNotIn("rejected", lineage_final["v002"])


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

    def test_second_replay_cycle_after_rejected_candidate_does_not_collide(self):
        """Regression for a live-run crash: cycle 0 proposes v001, dev-eval ties/rejects it (so
        ``current.json`` stays on the incumbent v000 while v001's directory and lineage entry
        survive), then cycle 1's replay must create v002 -- not recompute v001 and hit
        ``HarnessError: harness v001 already exists``."""
        def tie_run_research(prompts_dir, sub_root, questions, rounds):
            sub_task, _ = _make_task(name=os.path.basename(sub_root))
            return _seed_empty_run(sub_task)   # identical (empty) metrics -> tie -> rejected

        v1 = H.apply_patches(self.task, {"patches": [{"role": "critique", "mode": "append", "text": "CYCLE0"}],
                                          "rationale": "cycle 0"})
        self.assertEqual(v1, 1)
        verdict1 = H.accept(self.task, v1, tie_run_research, _no_op_log)
        self.assertFalse(verdict1["accepted"])
        self.assertEqual(H.current_version(self.task), H.INCUMBENT_VERSION)
        # the rejected candidate's directory and lineage entry are kept, not overwritten
        self.assertTrue(os.path.isdir(H.harness_dir(self.task, 1)))
        lineage_after_cycle0 = json.load(open(self.task.path("harness", "lineage.json")))
        self.assertIn("v001", lineage_after_cycle0)
        self.assertNotIn("rejected", lineage_after_cycle0["v001"])   # dev-eval reject, not template-guard

        # cycle 1's replay: apply_patches must not try to recreate v001
        v2 = H.apply_patches(self.task, {"patches": [{"role": "critique", "mode": "append", "text": "CYCLE1"}],
                                          "rationale": "cycle 1"})
        self.assertEqual(v2, 2)
        with open(os.path.join(H.harness_dir(self.task, 2), "role_critique.md")) as f:
            self.assertIn("CYCLE1", f.read())
        # v001's prompt set (and its lineage entry) is untouched by cycle 1's patch
        with open(os.path.join(H.harness_dir(self.task, 1), "role_critique.md")) as f:
            self.assertNotIn("CYCLE1", f.read())
        lineage_after_cycle1 = json.load(open(self.task.path("harness", "lineage.json")))
        self.assertIn("v001", lineage_after_cycle1)
        self.assertEqual(lineage_after_cycle1["v002"]["parent"], "v000")

        verdict2 = H.accept(self.task, v2, tie_run_research, _no_op_log)
        self.assertFalse(verdict2["accepted"])
        self.assertEqual(H.current_version(self.task), H.INCUMBENT_VERSION)


if __name__ == "__main__":
    unittest.main()
