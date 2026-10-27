"""Unit tests for the Cognee memory backend (``memory_cognee.py``): config/dataset resolution,
subprocess-based recall (success/timeout/locked/malformed), fail-open behaviour, lock-file lifecycle,
ingest-materials building, and the detached add+cognify write path.

Uses ``tests/fixtures/fake_cognee_runner.py`` run by the *system* ``sys.executable`` — never the real
cognee venv, never real Cognee data. ``DREAMRSI_NO_MEMORY=1`` (set by ``run_tests.sh``) would force
everything off; these tests unset it per-test and point ``venv_py``/``runner_script`` at the fake.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dream_rsi import memory as M  # noqa: E402
from dream_rsi import memory_cognee as MC  # noqa: E402
from dream_rsi.tree import atomic_write_json, read_json  # noqa: E402
from _util import make_temp_dir, rmtree  # noqa: E402

FAKE_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_cognee_runner.py")


class FakeTask:
    def __init__(self, tmp, memory=None, name="selftest"):
        self.root = os.path.join(tmp, ".dream-rsi")
        os.makedirs(self.root, exist_ok=True)
        self.project_dir = tmp
        self.data = {"name": name, "memory": memory or {}, "agent": {"worker": "claude"}}

    def __getitem__(self, k):
        return self.data[k]

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def log_file(self):
        return self.path("log.jsonl")

    def runs_dir(self):
        return self.path("runs")

    def dreams_dir(self):
        return self.path("dreams")

    def iteration_dir(self, t):
        return os.path.join(self.runs_dir(), f"iter_{int(t):04d}")

    def policies_dir(self):
        return self.path("policies")


def _fake_cfg(tmp, **overrides):
    task = FakeTask(tmp, memory={"cognee": {"venv_py": sys.executable, "runner_script": FAKE_RUNNER,
                                            "timeout_sec": 3, **overrides}})
    return task, MC.CogneeConfig.load(task)


def _no_disable_env():
    return os.environ.pop(M.DISABLE_ENV, None)


def _restore_disable_env(saved):
    if saved is not None:
        os.environ[M.DISABLE_ENV] = saved


class TestCogneeConfigResolution(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self._saved = _no_disable_env()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved)

    def test_dataset_defaults_to_slugged_project_basename(self):
        tmp = os.path.join(self.tmp, "My Cool Project")
        os.makedirs(tmp, exist_ok=True)
        task, cfg = _fake_cfg(tmp)
        self.assertEqual(cfg.dataset, "my-cool-project")
        self.assertEqual(cfg.recall_datasets, ["my-cool-project"])

    def test_explicit_dataset_and_recall_datasets(self):
        task, cfg = _fake_cfg(self.tmp, dataset="custom", recall_datasets=["a", "b"])
        self.assertEqual(cfg.dataset, "custom")
        self.assertEqual(cfg.recall_datasets, ["a", "b"])

    def test_invalid_write_mode_falls_back_to_end_of_run(self):
        task, cfg = _fake_cfg(self.tmp, write="bogus")
        self.assertEqual(cfg.write_mode, "end_of_run")

    def test_chunk_size_defaults_to_800_and_is_configurable(self):
        task, cfg = _fake_cfg(self.tmp)
        self.assertEqual(cfg.chunk_size, 800)
        task2, cfg2 = _fake_cfg(self.tmp, chunk_size=400)
        self.assertEqual(cfg2.chunk_size, 400)

    def test_disable_env_forces_off(self):
        os.environ[M.DISABLE_ENV] = "1"
        try:
            task, cfg = _fake_cfg(self.tmp, write="per_iteration")
            self.assertEqual(cfg.write_mode, "off")
            self.assertFalse(cfg.enabled())
        finally:
            del os.environ[M.DISABLE_ENV]

    def test_refuse_dev_and_restricted_datasets(self):
        self.assertIsNotNone(MC._refuse_dataset("dev"))
        self.assertIsNotNone(MC._refuse_dataset("restricted"))
        self.assertIsNotNone(MC._refuse_dataset("restricted-data"))
        self.assertIsNone(MC._refuse_dataset("tenstorrent"))

    def test_available_requires_venv_and_runner(self):
        task, cfg = _fake_cfg(self.tmp)
        self.assertTrue(cfg.available())
        task2, cfg2 = _fake_cfg(self.tmp, venv_py="/nonexistent/python")
        self.assertFalse(cfg2.available())


class TestSearchChunks(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self._saved = _no_disable_env()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved)

    def test_success_returns_results(self):
        _, cfg = _fake_cfg(self.tmp, recall_datasets=["tenstorrent"])
        out = MC.search_chunks(cfg, "normal query about kernels")
        self.assertEqual(len(out), 1)
        self.assertIn("fake chunk about", out[0]["text"])
        self.assertEqual(out[0]["dataset"], "tenstorrent")

    def test_real_cognee_hit_shape_with_uuid_id_parses_end_to_end(self):
        """Live-run bug (independent review, 2026-10-26): exercises memory_cognee.search_chunks()
        (and render_cognee_section on top of it) against the REAL cognee_runner.py output shape
        post-fix — a hit with a UUID rendered as a string id plus a numeric score — not just the
        simplified {"text","dataset"} shape the other fixture cases use."""
        _, cfg = _fake_cfg(self.tmp, recall_datasets=["tenstorrent"], enabled=True)
        out = MC.search_chunks(cfg, "REAL_SHAPE_TEST circular buffers reader kernel")
        self.assertEqual(len(out), 1)
        self.assertIn("real-shaped hit about", out[0]["text"])
        self.assertEqual(out[0]["dataset"], "tenstorrent")
        self.assertIsInstance(out[0]["id"], str)
        self.assertEqual(out[0]["score"], 0.87)
        section = MC.render_cognee_section(cfg, "REAL_SHAPE_TEST circular buffers reader kernel")
        self.assertIn("Source passages (Cognee)", section)
        self.assertIn("real-shaped hit about", section)

    def test_timeout_fails_open(self):
        _, cfg = _fake_cfg(self.tmp, timeout_sec=0.5)
        warned = []
        out = MC.search_chunks(cfg, "TIMEOUT_TEST please hang", warn=warned.append)
        self.assertEqual(out, [])
        self.assertTrue(any("timed out" in w for w in warned))

    def test_locked_graph_fails_open_with_distinct_warning(self):
        _, cfg = _fake_cfg(self.tmp)
        warned = []
        out = MC.search_chunks(cfg, "LOCKED_TEST query", warn=warned.append)
        self.assertEqual(out, [])
        self.assertTrue(any("locked" in w for w in warned))

    def test_oversized_legacy_chunk_capped_at_1500_chars(self):
        # a chunk ingested before chunk_size was passed explicitly (e.g. a whole document, with a
        # huge-context LLM provider) must never blow the prompt budget on the recall side either.
        _, cfg = _fake_cfg(self.tmp)
        out = MC.search_chunks(cfg, "OVERSIZED_TEST query")
        self.assertEqual(len(out), 1)
        self.assertLessEqual(len(out[0]["text"]), MC.MAX_HIT_CHARS)

    def test_rendered_section_also_bounded_per_hit(self):
        _, cfg = _fake_cfg(self.tmp, enabled=True)
        out = MC.render_cognee_section(cfg, "OVERSIZED_TEST query")
        self.assertIn("Source passages (Cognee)", out)
        # one bullet line for the one (capped) hit, well under the raw 5000-char original
        self.assertLess(len(out), 1000)

    def test_malformed_output_fails_open(self):
        _, cfg = _fake_cfg(self.tmp)
        warned = []
        out = MC.search_chunks(cfg, "MALFORMED_TEST query", warn=warned.append)
        self.assertEqual(out, [])
        self.assertTrue(any("malformed" in w for w in warned))

    def test_generic_error_fails_open(self):
        _, cfg = _fake_cfg(self.tmp)
        warned = []
        out = MC.search_chunks(cfg, "ERROR_TEST query", warn=warned.append)
        self.assertEqual(out, [])
        self.assertTrue(warned)

    def test_unavailable_returns_empty_without_subprocess(self):
        _, cfg = _fake_cfg(self.tmp, venv_py="/nonexistent/python")
        self.assertEqual(MC.search_chunks(cfg, "anything"), [])


class TestRenderCogneeSection(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self._saved = _no_disable_env()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved)

    def test_disabled_renders_nothing(self):
        _, cfg = _fake_cfg(self.tmp, enabled=False)
        self.assertEqual(MC.render_cognee_section(cfg, "query"), "")

    def test_enabled_with_hits_renders_section(self):
        _, cfg = _fake_cfg(self.tmp, enabled=True, recall_datasets=["tenstorrent"])
        out = MC.render_cognee_section(cfg, "query about kernels")
        self.assertIn("Source passages (Cognee)", out)
        self.assertIn("tenstorrent", out)

    def test_no_hits_renders_nothing(self):
        # ERROR_TEST yields no results but must not raise or render a header
        _, cfg = _fake_cfg(self.tmp, enabled=True)
        out = MC.render_cognee_section(cfg, "ERROR_TEST query")
        self.assertEqual(out, "")


class TestLockStatus(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)

    def test_no_lock_file(self):
        self.assertEqual(MC.lock_status(self.tmp), {"locked": False})

    def test_live_pid_is_locked(self):
        atomic_write_json(MC.ingest_lock_path(self.tmp), {"pid": os.getpid(), "started_at": "x", "dataset": "d"})
        st = MC.lock_status(self.tmp)
        self.assertTrue(st["locked"])
        self.assertEqual(st["pid"], os.getpid())

    def test_dead_pid_clears_stale_lock(self):
        # a pid essentially guaranteed not to be alive
        atomic_write_json(MC.ingest_lock_path(self.tmp), {"pid": 999999, "started_at": "x", "dataset": "d"})
        st = MC.lock_status(self.tmp)
        self.assertEqual(st, {"locked": False})
        self.assertFalse(os.path.exists(MC.ingest_lock_path(self.tmp)))


class TestBuildIngestMaterials(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)

    def test_end_of_run_scope_reuses_run_page(self):
        task = FakeTask(self.tmp)
        materials = MC.build_ingest_materials(task, scope="end_of_run")
        self.assertEqual(len(materials), 1)
        name, text = materials[0]
        self.assertEqual(name, "dream-rsi-run-summary.md")
        self.assertIn("Dream-RSI run", text)

    def test_per_iteration_scope_includes_proposals_and_lessons(self):
        task = FakeTask(self.tmp)
        it_dir = task.iteration_dir(1)
        node_dir = os.path.join(it_dir, "attempts", "b00a00")
        os.makedirs(node_dir, exist_ok=True)
        with open(os.path.join(node_dir, "proposal.md"), "w") as f:
            f.write("A cache-aware tiling mechanism.")
        atomic_write_json(os.path.join(node_dir, "lessons.json"),
                          [{"lesson": "tiling helps", "kind": "procedural", "applies_when": "wide grids"}])
        atomic_write_json(os.path.join(it_dir, "live_cycle_manifest.json"), {"iteration": 1, "best_score": 0.9})
        materials = MC.build_ingest_materials(task, scope="per_iteration", iteration=1)
        self.assertEqual(len(materials), 1)
        name, text = materials[0]
        self.assertEqual(name, "dream-rsi-iter-0001-summary.md")
        self.assertIn("cache-aware tiling", text)
        self.assertIn("tiling helps", text)
        self.assertIn("b00a00", text)

    def test_never_includes_whole_node_tree_files(self):
        # the per-iteration material must not embed e.g. a large source artifact verbatim
        task = FakeTask(self.tmp)
        it_dir = task.iteration_dir(1)
        node_dir = os.path.join(it_dir, "attempts", "b00a00")
        os.makedirs(node_dir, exist_ok=True)
        with open(os.path.join(node_dir, "solution.py"), "w") as f:
            f.write("print('this is the evaluated artifact, not durable knowledge')\n" * 50)
        atomic_write_json(os.path.join(it_dir, "live_cycle_manifest.json"), {"iteration": 1})
        _, text = MC.build_ingest_materials(task, scope="per_iteration", iteration=1)[0]
        self.assertNotIn("this is the evaluated artifact", text)


class TestStartDetachedIngest(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self._saved = _no_disable_env()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved)

    def test_dry_run_never_touches_lock_or_subprocess(self):
        task, cfg = _fake_cfg(self.tmp, write="end_of_run")
        res = MC.start_detached_ingest(task, cfg, scope="end_of_run", dry_run=True)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["materials"], ["dream-rsi-run-summary.md"])
        self.assertEqual(MC.lock_status(cfg.run_root), {"locked": False})

    def test_refused_dataset_never_spawns(self):
        task, cfg = _fake_cfg(self.tmp, dataset="restricted-data", write="end_of_run")
        warned = []
        res = MC.start_detached_ingest(task, cfg, scope="end_of_run", warn=warned.append)
        self.assertTrue(res.get("skipped"))
        self.assertIn("restricted", res["reason"])
        self.assertEqual(MC.lock_status(cfg.run_root), {"locked": False})

    def test_write_mode_off_skips(self):
        task, cfg = _fake_cfg(self.tmp, write="off")
        res = MC.start_detached_ingest(task, cfg, scope="end_of_run")
        self.assertEqual(res, {"skipped": True, "reason": "memory.cognee.write=off"})

    def test_already_locked_skips_without_second_spawn(self):
        task, cfg = _fake_cfg(self.tmp, write="end_of_run", dataset="tenstorrent")
        atomic_write_json(MC.ingest_lock_path(cfg.run_root), {"pid": os.getpid(), "started_at": "x", "dataset": "d"})
        warned = []
        res = MC.start_detached_ingest(task, cfg, scope="end_of_run", warn=warned.append)
        self.assertEqual(res["reason"], "already running")
        self.assertTrue(any("already running" in w for w in warned))

    def test_successful_detached_ingest_writes_materials_and_clears_lock(self):
        task, cfg = _fake_cfg(self.tmp, write="end_of_run", dataset="tenstorrent")
        receipt = os.path.join(self.tmp, "receipt.json")
        env_saved = os.environ.get("FAKE_COGNEE_RECEIPT")
        os.environ["FAKE_COGNEE_RECEIPT"] = receipt
        try:
            res = MC.start_detached_ingest(task, cfg, scope="end_of_run")
            self.assertTrue(res["started"])
            # lock must be present immediately after spawn
            self.assertTrue(MC.lock_status(cfg.run_root)["locked"])
            for _ in range(50):
                if os.path.exists(receipt):
                    break
                time.sleep(0.1)
            self.assertTrue(os.path.exists(receipt), "fake runner never wrote its receipt")
            data = read_json(receipt)
            self.assertEqual(data["dataset"], "tenstorrent")
            self.assertEqual(len(data["files"]), 1)
            self.assertEqual(data["chunk_size"], 800, "default chunk_size must be passed explicitly")
            for _ in range(50):
                if not MC.lock_status(cfg.run_root)["locked"]:
                    break
                time.sleep(0.1)
            self.assertFalse(MC.lock_status(cfg.run_root)["locked"], "fake runner must remove its own lock file")
        finally:
            if env_saved is None:
                os.environ.pop("FAKE_COGNEE_RECEIPT", None)
            else:
                os.environ["FAKE_COGNEE_RECEIPT"] = env_saved

    def test_custom_chunk_size_passed_through_to_subprocess(self):
        task, cfg = _fake_cfg(self.tmp, write="end_of_run", dataset="tenstorrent", chunk_size=500)
        self.assertEqual(cfg.chunk_size, 500)
        receipt = os.path.join(self.tmp, "receipt2.json")
        env_saved = os.environ.get("FAKE_COGNEE_RECEIPT")
        os.environ["FAKE_COGNEE_RECEIPT"] = receipt
        try:
            MC.start_detached_ingest(task, cfg, scope="end_of_run")
            for _ in range(50):
                if os.path.exists(receipt):
                    break
                time.sleep(0.1)
            self.assertTrue(os.path.exists(receipt))
            self.assertEqual(read_json(receipt)["chunk_size"], 500)
        finally:
            if env_saved is None:
                os.environ.pop("FAKE_COGNEE_RECEIPT", None)
            else:
                os.environ["FAKE_COGNEE_RECEIPT"] = env_saved

    def test_two_concurrent_calls_only_one_spawns(self):
        """Should-fix (independent review, 2026-10-26): the lock must be acquired atomically
        before Popen, not checked-then-written-after — two calls racing on the same run_root must
        result in exactly one spawn, never two."""
        task, cfg = _fake_cfg(self.tmp, write="end_of_run", dataset="SLOW_TEST")
        env_saved = os.environ.get("FAKE_COGNEE_SLEEP")
        os.environ["FAKE_COGNEE_SLEEP"] = "1.0"   # slow enough that a real race would be caught
        results = []
        barrier = threading.Barrier(2)

        def call():
            barrier.wait()
            results.append(MC.start_detached_ingest(task, cfg, scope="end_of_run"))

        try:
            threads = [threading.Thread(target=call) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            started = [r for r in results if r.get("started")]
            skipped = [r for r in results if r.get("skipped")]
            self.assertEqual(len(results), 2, results)
            self.assertEqual(len(started), 1, f"expected exactly one spawn, got: {results}")
            self.assertEqual(len(skipped), 1)
            self.assertEqual(skipped[0]["reason"], "already running")
            for _ in range(100):
                if not MC.lock_status(cfg.run_root)["locked"]:
                    break
                time.sleep(0.1)
            self.assertFalse(MC.lock_status(cfg.run_root)["locked"], "the slow fake runner must still clear its own lock")
        finally:
            if env_saved is None:
                os.environ.pop("FAKE_COGNEE_SLEEP", None)
            else:
                os.environ["FAKE_COGNEE_SLEEP"] = env_saved


class TestCheckIncludesCognee(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self._saved = _no_disable_env()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved)

    def test_check_reports_cognee_block(self):
        task = FakeTask(self.tmp, memory={"honcho": {"recall_enabled": False, "record_enabled": False},
                                          "llm_wiki": {"enabled": False},
                                          "cognee": {"venv_py": sys.executable, "runner_script": FAKE_RUNNER,
                                                     "dataset": "tenstorrent"}})
        out = M.check(task)
        self.assertIn("cognee", out)
        self.assertTrue(out["cognee"]["venv_present"])
        self.assertEqual(out["cognee"]["dataset"], "tenstorrent")
        self.assertEqual(out["cognee"]["lock"], {"locked": False})


if __name__ == "__main__":
    unittest.main()
