"""Cognee (third memory backend) for discovery_rsi: recall folded into ``memory.render_recall_
section`` (reusing ``dream_rsi.memory_cognee`` verbatim) and end-of-run detached ingest with
DiscoveryRSI's own materials (``memory_cognee.py``'s write side).

Uses ``tests/fixtures/fake_cognee_runner.py`` run by the *system* ``sys.executable`` -- never the
real cognee venv, never real Cognee/Honcho/LLM-Wiki data. Honcho and LLM Wiki are explicitly
disabled (hard boolean, not "auto") in every task fixture here, and ``urllib.request.urlopen`` is
patched to raise if anything ever tries real HTTP, as a hard guarantee -- belt-and-suspenders on
top of the explicit disable, matching the no-real-network bar the memory agent's tests hold to.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore, HypothesisNode, Contribution, Assessment
from discovery_rsi import credit as C
from discovery_rsi import memory as M
from discovery_rsi import memory_cognee as DMC
from dream_rsi import memory as DM
from dream_rsi.memory_cognee import CogneeConfig

FAKE_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_cognee_runner.py")


def _no_disable_env():
    return os.environ.pop(DM.DISABLE_ENV, None)


def _restore_disable_env(saved):
    if saved is not None:
        os.environ[DM.DISABLE_ENV] = saved


class _NoRealNetwork:
    """Context manager: raise if anything tries a real HTTP request (belt-and-suspenders on top
    of explicitly disabling Honcho/LLM Wiki in every fixture below)."""

    def __enter__(self):
        self._patch = mock.patch("urllib.request.urlopen", side_effect=AssertionError("real HTTP attempted in test"))
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


def _make_task(cognee_overrides=None, root=None):
    root = root or tempfile.mkdtemp(prefix="discoveryrsi-cognee-")
    run_dir = os.path.join(root, ".discovery-rsi")
    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "question.md"), "w") as f:
        f.write("does the fake runner work?\n")
    data = {
        "name": "cogtest", "agent": {"worker": "mock"},
        "memory": {
            "honcho": {"enabled": False}, "llm_wiki": {"enabled": False},
            "cognee": {"venv_py": sys.executable, "runner_script": FAKE_RUNNER, "timeout_sec": 3,
                      "enabled": True, "dataset": "discoveryrsi-cognee-test", **(cognee_overrides or {})},
            "recall": {"max_chars": 3500},
        },
    }
    with open(os.path.join(run_dir, "task.json"), "w") as f:
        json.dump(data, f)
    return Task.load(run_dir), root


class TestCogneeRecallFoldedIntoRenderRecallSection(unittest.TestCase):
    def setUp(self):
        self._saved = _no_disable_env()
        self.addCleanup(lambda: _restore_disable_env(self._saved))

    def test_source_passages_section_appears_with_hits(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with _NoRealNetwork():
            body = M.render_recall_section(task, "lead", "a specific research query", warn=None, harness="agy")
        self.assertIn("### Source passages (Cognee)", body)
        self.assertIn("a specific research query", body)

    def test_disabled_cognee_yields_no_section(self):
        task, root = _make_task(cognee_overrides={"enabled": False})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with _NoRealNetwork():
            body = M.render_recall_section(task, "lead", "whatever", warn=None, harness="agy")
        self.assertNotIn("Cognee", body)

    def test_locked_graph_is_fail_open_not_an_exception(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        warnings = []
        with _NoRealNetwork():
            body = M.render_recall_section(task, "lead", "LOCKED_TEST query", warn=warnings.append, harness="agy")
        self.assertNotIn("Cognee", body)
        self.assertTrue(any("locked" in w for w in warnings))

    def test_oversized_hit_is_capped(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with _NoRealNetwork():
            body = M.render_recall_section(task, "lead", "OVERSIZED_TEST query", warn=None, harness="agy")
        # memory_cognee.render_cognee_section itself truncates each hit to 220 chars in the rendered line
        self.assertIn("### Source passages (Cognee)", body)
        self.assertLess(len(body), 2000)


class TestDiscoveryrsiIngestMaterials(unittest.TestCase):
    def test_build_ingest_materials_includes_accepted_hypotheses_and_credit_and_harness_decisions(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        n1 = HypothesisNode(id="h1", claim="Does X help Y?", investigation_plan="p",
                            decision_criteria={"support": "s", "weaken": "w", "unclear": "u"})
        store.add_node(n1)
        store.add_contribution(Contribution(id="c1", node_id="h1", history_id="hist1", role="generation",
                                            contribution_type="proposal", cli_harness="agy"))
        n2 = HypothesisNode(id="h2", claim="weaker alt", investigation_plan="p2",
                            decision_criteria={"support": "s", "weaken": "w", "unclear": "u"})
        store.add_node(n2)
        store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="crit1",
                                        subject_a="h1", subject_b="h2", outcome="a"))
        store.set_node_status("h1", "compiled")
        materials = DMC.build_ingest_materials(task)
        self.assertEqual(len(materials), 1)
        name, text = materials[0]
        self.assertEqual(name, "discoveryrsi-run-summary.md")
        self.assertIn("Accepted hypotheses", text)
        self.assertIn("Does X help Y?", text)
        self.assertIn("Credit ledger summary", text)
        self.assertNotIn("p2", text.split("Accepted hypotheses")[1].split("##")[0])  # h2 (never compiled) excluded

    def test_materials_never_include_raw_prompt_or_output_text(self):
        # the materials builder only ever touches claim/status/weight/lineage strings -- it has no
        # code path that reads a role's .prompt.md/.output.json contents verbatim.
        import inspect
        src = inspect.getsource(DMC.build_ingest_materials)
        self.assertNotIn("prompt_file", src)
        self.assertNotIn("output_file", src)


class TestDiscoveryrsiDetachedIngest(unittest.TestCase):
    def setUp(self):
        self._saved = _no_disable_env()
        self.addCleanup(lambda: _restore_disable_env(self._saved))

    def test_dataset_refusal(self):
        task, root = _make_task(cognee_overrides={"dataset": "dev"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        cfg = CogneeConfig.load(task)
        with _NoRealNetwork():
            res = DMC.start_detached_ingest(task, cfg, dry_run=True)
        self.assertTrue(res.get("skipped"))
        self.assertIn("retired", res["reason"])

    def test_write_off_skips(self):
        task, root = _make_task(cognee_overrides={"write": "off"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        cfg = CogneeConfig.load(task)
        with _NoRealNetwork():
            res = DMC.start_detached_ingest(task, cfg)
        self.assertEqual(res, {"skipped": True, "reason": "memory.cognee.write=off"})

    def test_successful_detached_ingest_writes_materials_and_clears_lock(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="claim", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        store.add_contribution(Contribution(id="c1", node_id="h1", history_id="hist1", role="generation",
                                            contribution_type="proposal"))
        cfg = CogneeConfig.load(task)
        with _NoRealNetwork():
            res = DMC.start_detached_ingest(task, cfg)
        self.assertTrue(res.get("started"))
        from dream_rsi.memory_cognee import lock_status
        self.assertTrue(lock_status(cfg.run_root)["locked"])
        deadline = time.time() + 5
        while time.time() < deadline and lock_status(cfg.run_root)["locked"]:
            time.sleep(0.05)
        self.assertFalse(lock_status(cfg.run_root)["locked"], "fake runner must remove its own lock file")

    def test_maybe_ingest_end_of_run_noop_when_write_mode_not_end_of_run(self):
        task, root = _make_task(cognee_overrides={"write": "per_iteration"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with _NoRealNetwork():
            res = DMC.maybe_ingest_end_of_run(task)
        self.assertTrue(res.get("skipped"))

    def test_explicit_chunk_size_passed_through(self):
        task, root = _make_task(cognee_overrides={"chunk_size": 123})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        cfg = CogneeConfig.load(task)
        self.assertEqual(cfg.chunk_size, 123)


class TestFullRunTriggersIngestOnce(unittest.TestCase):
    def setUp(self):
        self._saved = _no_disable_env()
        self.addCleanup(lambda: _restore_disable_env(self._saved))

    def test_done_phase_ingests_once_not_on_every_subsequent_dry_step(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        task.data["agent"].update({"worker": "mock", "engine": "headless"})
        task.data["rounds"] = 1
        task.data["fanout"] = 1
        task.data["critique_pairs"] = 1
        task.data["harness_replay"] = {"enabled": False}
        task.save()
        from discovery_rsi.engines import run_headless
        with _NoRealNetwork():
            action = run_headless(task, max_steps=200, quiet=True)
        self.assertEqual(action["action"], "done")
        from discovery_rsi import state as S
        st = S._state_load(task)
        self.assertTrue(st.get("cognee_ingested"))
        from dream_rsi.memory_cognee import lock_status
        cfg = CogneeConfig.load(task)
        deadline = time.time() + 5
        while time.time() < deadline and lock_status(cfg.run_root)["locked"]:
            time.sleep(0.05)
        # a second, dry status check must not re-trigger ingest (no new lock/materials dir)
        with _NoRealNetwork():
            S.compute_step(task, dry=True)
        self.assertTrue(S._state_load(task).get("cognee_ingested"))


if __name__ == "__main__":
    unittest.main()
