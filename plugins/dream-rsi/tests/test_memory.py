"""Unit tests for the continual-learning memory layer (``memory.py`` + ``memory_record.py``):
workspace/wiki-project resolution, recall rendering + size cap, lesson harvesting, conclusion dedupe,
fail-open behaviour when a backend is down, and wiki page write + index idempotency.

Uses local stub HTTP servers (stdlib ``http.server``) for both backends — never a real Honcho or
LLM Wiki instance. ``DREAMRSI_NO_MEMORY=1`` (set by ``run_tests.sh``) would otherwise force every
backend off; these tests explicitly re-enable against the stub by unsetting it per-test.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dream_rsi import memory as M  # noqa: E402
from dream_rsi import memory_record as MR  # noqa: E402
from dream_rsi.tree import atomic_write_json, read_json  # noqa: E402
from _util import init_toy_task, make_temp_dir, rmtree  # noqa: E402


# ---------------------------------------------------------------------------- stub servers
class _StubHandler(BaseHTTPRequestHandler):
    """Records every request on ``self.server.requests`` and answers from ``self.server.routes``:
    a dict ``{(method, path_or_regex_str): response_dict_or_callable}``; unmatched paths get ``{}``."""

    def _handle(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except json.JSONDecodeError:
            body = None
        self.server.requests.append({"method": method, "path": self.path, "body": body})
        resp = {}
        # exact match first, then longest-prefix-first (otherwise "/conclusions" would shadow the
        # more specific "/conclusions/query" since dict order is insertion order, not path length).
        candidates = [(m, p, h) for (m, p), h in self.server.routes.items() if m == method]
        for m, p, handler in sorted(candidates, key=lambda x: (x[1] != self.path, -len(x[1]))):
            if p == self.path or self.path.startswith(p):
                resp = handler(body) if callable(handler) else handler
                break
        out = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self): self._handle("GET")   # noqa: N802
    def do_POST(self): self._handle("POST")  # noqa: N802

    def log_message(self, fmt, *args):
        pass


class StubServer:
    def __init__(self, routes: dict):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        self.server.requests = []
        self.server.routes = routes
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @property
    def requests(self):
        return self.server.requests

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def honcho_routes(conclusions_by_query=None, query_delay=0.0):
    conclusions_by_query = conclusions_by_query or {}

    def query(body):
        if query_delay:
            import time as _time
            _time.sleep(query_delay)
        q = (body or {}).get("query", "")
        for needle, result in conclusions_by_query.items():
            if needle in q:
                return result
        return []

    def create(body):
        items = (body or {}).get("conclusions", [])
        return [{"id": f"c{i}", **it} for i, it in enumerate(items)]

    return {
        ("GET", "/health"): {"status": "ok"},
        ("POST", "/v3/workspaces"): {},
        ("POST", "/v3/workspaces/ws/peers"): {},
        ("POST", "/v3/workspaces/ws/sessions"): {},
        ("POST", "/v3/workspaces/ws/conclusions/query"): query,
        ("POST", "/v3/workspaces/ws/conclusions"): create,
    }


def wiki_routes(project_dir, hits=None):
    hits = hits or []
    return {
        ("GET", "/health"): {"ok": True},
        ("GET", "/projects"): {"projects": [{"id": project_dir, "path": project_dir, "name": "p", "current": True}]},
        ("POST", f"/projects/{project_dir.replace('/', '%2F')}/search"): {"results": hits},
        ("POST", f"/projects/{project_dir.replace('/', '%2F')}/pages/embed"): {"result": {"status": "ok"}},
    }


def _random_lesson_text(seed: int) -> str:
    """Deterministic but mutually dissimilar text — _dedupe_new's difflib ratio would otherwise
    collapse near-identical "lesson N" strings into one line before a cap/budget test ever sees
    more than one candidate."""
    import random
    rnd = random.Random(seed)
    words = ["".join(rnd.choices("abcdefghijklmnopqrstuvwxyz", k=8)) for _ in range(6)]
    return " ".join(words)


class FakeTask:
    """Minimal stand-in for ``config.Task`` for tests that don't need a full run directory."""

    def __init__(self, tmp, memory=None, name="selftest"):
        self.root = os.path.join(tmp, ".dream-rsi")
        os.makedirs(self.root, exist_ok=True)
        self.project_dir = tmp
        self.data = {"name": name, "memory": memory or {"honcho": {}, "llm_wiki": {}, "recall": {}},
                     "agent": {"worker": "claude"}}

    def __getitem__(self, k):
        return self.data[k]

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def log_file(self):
        return self.path("log.jsonl")


def _no_disable_env():
    saved = os.environ.pop(M.DISABLE_ENV, None)
    return saved


def _restore_disable_env(saved):
    if saved is not None:
        os.environ[M.DISABLE_ENV] = saved


# ---------------------------------------------------------------------------- harness-aware peer naming (1.5.0)
class TestHarnessPeerTemplating(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)

    def _cfg(self, **overrides):
        t = FakeTask(self.tmp, memory={"honcho": overrides, "llm_wiki": {}, "recall": {}})
        return M.MemoryConfig.load(t)

    def test_default_templates_per_harness(self):
        cfg = self._cfg()
        self.assertEqual(cfg.discovery_peer_for("agy"), "agy-dream-discovery")
        self.assertEqual(cfg.discovery_peer_for("claude"), "claude-dream-discovery")
        self.assertEqual(cfg.developer_peer_for("codex"), "codex-dream-developer")

    def test_missing_harness_falls_back_to_claude(self):
        cfg = self._cfg()
        self.assertEqual(cfg.discovery_peer_for(None), "claude-dream-discovery")
        self.assertEqual(cfg.discovery_peer_for(""), "claude-dream-discovery")

    def test_orchestrator_peer_is_harness_agnostic_shared_pool(self):
        cfg = self._cfg()
        self.assertEqual(cfg.orchestrator_peer, "dream-rsi-pool")

    def test_literal_override_honored_verbatim_for_every_harness(self):
        cfg = self._cfg(discovery_peer="my-fixed-peer")
        self.assertEqual(cfg.discovery_peer_for("agy"), "my-fixed-peer")
        self.assertEqual(cfg.discovery_peer_for("codex"), "my-fixed-peer")


class TestHarnessAwareRecallQuery(unittest.TestCase):
    """render_recall_section(..., harness=...) must query both the harness-specific discovery peer
    and the shared pool peer, so harnesses learn from each other but stay attributable."""

    def setUp(self):
        self._saved_disable = _no_disable_env()
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved_disable)

    def test_queries_both_shared_pool_and_harness_peer(self):
        srv = StubServer(honcho_routes())
        try:
            t = FakeTask(self.tmp, memory={"honcho": {"base_url": srv.url, "workspace": "ws", "recall_enabled": True},
                                           "llm_wiki": {"enabled": False},
                                           "cognee": {"enabled": False}, "recall": {}})
            with open(t.path("problem.md"), "w") as f:
                f.write("x")
            os.makedirs(os.path.dirname(t.path("problem.md")), exist_ok=True)
            with open(t.path("problem.md"), "w") as f:
                f.write("Optimize the kernel.")
            t.data["problem_file"] = "problem.md"
            M.render_recall_section(t, "query", harness="agy")
            queries = [r for r in srv.requests if r["path"] == "/v3/workspaces/ws/conclusions/query"]
            observers = {q["body"]["filters"]["observer"] for q in queries}
            self.assertEqual(observers, {"dream-rsi-pool", "agy-dream-discovery"})
        finally:
            srv.stop()

    def test_default_harness_claude_collapses_to_one_query_when_peers_differ(self):
        # claude's discovery peer ("claude-dream-discovery") differs from the shared pool
        # ("dream-rsi-pool") by default, so this is still two distinct queries, not a dedup case.
        srv = StubServer(honcho_routes())
        try:
            t = FakeTask(self.tmp, memory={"honcho": {"base_url": srv.url, "workspace": "ws", "recall_enabled": True},
                                           "llm_wiki": {"enabled": False},
                                           "cognee": {"enabled": False}, "recall": {}})
            os.makedirs(os.path.dirname(t.path("problem.md")), exist_ok=True)
            with open(t.path("problem.md"), "w") as f:
                f.write("Optimize.")
            t.data["problem_file"] = "problem.md"
            M.render_recall_section(t, "query")   # default harness="claude"
            queries = [r for r in srv.requests if r["path"] == "/v3/workspaces/ws/conclusions/query"]
            self.assertEqual(len(queries), 2)
        finally:
            srv.stop()


class _NeverProbe:
    """Stand-in for a Honcho/LLM Wiki client whose .reachable() must never be called when the
    pref is an explicit bool (``_effective`` should short-circuit without probing)."""

    def reachable(self):
        raise AssertionError(".reachable() must not be called for an explicit enabled/disabled pref")


class TestHonchoEnabledIndependentOfLegacyFlag(unittest.TestCase):
    """Should-fix (independent review, 2026-10-26): recall_enabled must win outright — the legacy
    memory.honcho.enabled flag (a separate system, the milestone logger) must never re-enable it."""

    def setUp(self):
        self._saved_disable = _no_disable_env()   # testing explicit prefs, not the kill switch
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved_disable)

    def _cfg(self, enabled, recall_enabled):
        t = FakeTask(self.tmp, memory={"honcho": {"enabled": enabled, "recall_enabled": recall_enabled},
                                       "llm_wiki": {}, "recall": {}})
        return M.MemoryConfig.load(t)

    def test_explicit_recall_false_wins_over_legacy_enabled_true(self):
        cfg = self._cfg(enabled=True, recall_enabled=False)
        self.assertFalse(cfg.honcho_enabled(_NeverProbe()))

    def test_explicit_recall_true_wins_over_legacy_enabled_false(self):
        cfg = self._cfg(enabled=False, recall_enabled=True)
        self.assertTrue(cfg.honcho_enabled(_NeverProbe()))

    def test_recording_already_independent_of_legacy_flag(self):
        # record_enabled never had this bug (no `or`), confirming the fix doesn't touch it.
        t = FakeTask(self.tmp, memory={"honcho": {"enabled": True, "record_enabled": False},
                                       "llm_wiki": {}, "recall": {}})
        cfg = M.MemoryConfig.load(t)
        self.assertFalse(cfg.honcho_recording_enabled(_NeverProbe()))


# ---------------------------------------------------------------------------- workspace resolution
class TestWorkspaceResolution(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self._env = {k: os.environ.pop(k, None) for k in ("HONCHO_WORKSPACE_ID", "HONCHO_WORKSPACE")}

    def tearDown(self):
        rmtree(self.tmp)
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v

    def test_default_is_infra(self):
        ws, dev = M.resolve_honcho_workspace(self.tmp, {})
        self.assertEqual((ws, dev), ("infra", False))

    def test_explicit_cfg_wins(self):
        ws, dev = M.resolve_honcho_workspace(self.tmp, {"workspace": "myws"})
        self.assertEqual((ws, dev), ("myws", False))

    def test_env_workspace_id_used(self):
        os.environ["HONCHO_WORKSPACE_ID"] = "fromenv"
        ws, dev = M.resolve_honcho_workspace(self.tmp, {})
        self.assertEqual((ws, dev), ("fromenv", False))

    def test_mcp_json_walked_up(self):
        sub = os.path.join(self.tmp, "a", "b", "c")
        os.makedirs(sub, exist_ok=True)
        atomic_write_json(os.path.join(self.tmp, ".mcp.json"),
                          {"mcpServers": {"honcho": {"env": {"HONCHO_WORKSPACE_ID": "fromfile"}}}})
        ws, dev = M.resolve_honcho_workspace(sub, {})
        self.assertEqual((ws, dev), ("fromfile", False))

    def test_env_beats_mcp_json(self):
        atomic_write_json(os.path.join(self.tmp, ".mcp.json"),
                          {"mcpServers": {"honcho": {"env": {"HONCHO_WORKSPACE_ID": "fromfile"}}}})
        os.environ["HONCHO_WORKSPACE_ID"] = "fromenv"
        ws, _ = M.resolve_honcho_workspace(self.tmp, {})
        self.assertEqual(ws, "fromenv")

    def test_dev_workspace_refused_from_env(self):
        os.environ["HONCHO_WORKSPACE_ID"] = "dev"
        ws, dev = M.resolve_honcho_workspace(self.tmp, {})
        self.assertEqual((ws, dev), ("infra", True))

    def test_dev_workspace_refused_from_cfg(self):
        ws, dev = M.resolve_honcho_workspace(self.tmp, {"workspace": "dev"})
        self.assertEqual((ws, dev), ("infra", True))

    def test_dev_workspace_refused_from_mcp_json(self):
        atomic_write_json(os.path.join(self.tmp, ".mcp.json"),
                          {"mcpServers": {"honcho": {"env": {"HONCHO_WORKSPACE_ID": "dev"}}}})
        ws, dev = M.resolve_honcho_workspace(self.tmp, {})
        self.assertEqual((ws, dev), ("infra", True))


# ---------------------------------------------------------------------------- lesson harvesting
class TestLessonHarvesting(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)

    def test_missing_file_returns_empty(self):
        self.assertEqual(MR.harvest_lessons(self.tmp), [])

    def test_malformed_not_a_list_returns_empty_and_warns(self):
        atomic_write_json(os.path.join(self.tmp, "lessons.json"), {"not": "a list"})
        warned = []
        self.assertEqual(MR.harvest_lessons(self.tmp, warn=warned.append), [])
        self.assertTrue(warned)

    def test_entries_missing_lesson_are_skipped_individually(self):
        atomic_write_json(os.path.join(self.tmp, "lessons.json"), [
            {"lesson": "keep batches parallel", "kind": "procedural", "applies_when": "wide grids"},
            {"kind": "pitfall"},            # no 'lesson' -> dropped
            "not a dict",                    # dropped
        ])
        out = MR.harvest_lessons(self.tmp)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["lesson"], "keep batches parallel")
        self.assertEqual(out[0]["applies_when"], "wide grids")

    def test_invalid_kind_defaults_to_factual(self):
        atomic_write_json(os.path.join(self.tmp, "lessons.json"), [{"lesson": "x", "kind": "bogus"}])
        out = MR.harvest_lessons(self.tmp)
        self.assertEqual(out[0]["kind"], "factual")

    def test_confidence_clamped(self):
        atomic_write_json(os.path.join(self.tmp, "lessons.json"), [{"lesson": "x", "confidence": 5}])
        out = MR.harvest_lessons(self.tmp)
        self.assertEqual(out[0]["confidence"], 1.0)

    def test_max_lessons_per_file(self):
        atomic_write_json(os.path.join(self.tmp, "lessons.json"),
                          [{"lesson": f"l{i}"} for i in range(MR.MAX_LESSONS_PER_FILE + 10)])
        out = MR.harvest_lessons(self.tmp)
        self.assertEqual(len(out), MR.MAX_LESSONS_PER_FILE)


class TestDedupe(unittest.TestCase):
    def test_dedupe_new_drops_near_identical(self):
        out = MR._dedupe_new(["keep batches parallel when grid is wide",
                              "keep batches parallel when the grid is wide",  # near-identical
                              "never retry a disqualified policy verbatim"])
        self.assertEqual(len(out), 2)


# ---------------------------------------------------------------------------- recall rendering
class TestRenderRecallSection(unittest.TestCase):
    def setUp(self):
        self._saved_disable = _no_disable_env()
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved_disable)

    def _task(self, memory):
        # cognee off by default here too: this class unsets DREAMRSI_NO_MEMORY, and render_recall_section
        # always calls into memory_cognee — without this, "cognee" defaulting to "auto" would spawn a
        # real subprocess against the real venv on this machine (self-discovered 2026-10-26).
        memory = {**memory, "cognee": memory.get("cognee", {"enabled": False})}
        t = FakeTask(self.tmp, memory=memory)
        with open(t.path("problem.md"), "w") as f:
            pass
        os.makedirs(os.path.dirname(t.path("problem.md")), exist_ok=True)
        with open(t.path("problem.md"), "w") as f:
            f.write("Optimize the kernel for throughput.")
        t.data["problem_file"] = "problem.md"
        return t

    def test_disabled_renders_nothing(self):
        t = self._task({"honcho": {"recall_enabled": False}, "llm_wiki": {"enabled": False}, "recall": {}})
        self.assertEqual(M.render_recall_section(t, "query"), "")

    def test_honcho_hits_rendered(self):
        srv = StubServer(honcho_routes({"query": [{"content": "batching helps on wide grids"}]}))
        try:
            t = self._task({"honcho": {"base_url": srv.url, "workspace": "ws", "recall_enabled": True},
                            "llm_wiki": {"enabled": False}, "recall": {}})
            out = M.render_recall_section(t, "query about kernels")
            self.assertIn("Prior learnings", out)
            self.assertIn("batching helps on wide grids", out)
        finally:
            srv.stop()

    def test_wiki_hits_rendered(self):
        pdir = self.tmp
        srv = StubServer(wiki_routes(pdir, hits=[{"title": "Batching notes", "path": "wiki/batching.md",
                                                   "snippet": "parallel batches win on wide grids"}]))
        try:
            t = self._task({"honcho": {"enabled": False, "recall_enabled": False},
                            "llm_wiki": {"base_url": srv.url, "enabled": True}, "recall": {}})
            out = M.render_recall_section(t, "query")
            self.assertIn("Batching notes", out)
            self.assertIn("parallel batches win", out)
        finally:
            srv.stop()

    def test_size_cap_truncates(self):
        many = [{"content": f"lesson number {i} about kernels and batching behavior and grids"} for i in range(200)]
        srv = StubServer(honcho_routes({"query": many}))
        try:
            t = self._task({"honcho": {"base_url": srv.url, "workspace": "ws", "recall_enabled": True},
                            "llm_wiki": {"enabled": False}, "recall": {"max_chars": 500}})
            out = M.render_recall_section(t, "query")
            self.assertLessEqual(len(out), 600)   # cap + truncation note overhead
            self.assertIn("truncated", out)
        finally:
            srv.stop()

    def test_fail_open_when_unreachable(self):
        t = self._task({"honcho": {"base_url": "http://127.0.0.1:1", "workspace": "ws", "recall_enabled": True},
                        "llm_wiki": {"enabled": False}, "recall": {}})
        warned = []
        try:
            out = M.render_recall_section(t, "query", warn=warned.append)
        except Exception as e:  # noqa: BLE001
            self.fail(f"render_recall_section raised {type(e).__name__}: {e}")
        self.assertEqual(out, "")


# ---------------------------------------------------------------------------- MemoryContext.on_event
class TestMemoryContextOnEvent(unittest.TestCase):
    def setUp(self):
        self._saved_disable = _no_disable_env()
        self.tmp = make_temp_dir()

    def tearDown(self):
        rmtree(self.tmp)
        _restore_disable_env(self._saved_disable)

    def _task_with_attempt(self, honcho_base, lessons=None, score=0.9, fail_class="ok"):
        # cognee explicitly off: this class unsets DREAMRSI_NO_MEMORY to test Honcho recall against a
        # stub server, but must never fall through to the real Cognee venv/data (self-discovered
        # 2026-10-26 — see test_memory_cognee.py's hermeticity notes).
        t = FakeTask(self.tmp, memory={"honcho": {"base_url": honcho_base, "workspace": "ws",
                                                   "recall_enabled": False, "record_enabled": True},
                                        "llm_wiki": {"enabled": False},
                                        "cognee": {"enabled": False, "write": "off"}, "recall": {}})
        node_dir = os.path.join(t.root, "runs", "iter_0001", "attempts", "b00a00")
        os.makedirs(node_dir, exist_ok=True)
        with open(os.path.join(node_dir, "proposal.md"), "w") as f:
            f.write("Use a cache-aware tiling mechanism.")
        if lessons is not None:
            atomic_write_json(os.path.join(node_dir, "lessons.json"), lessons)

        def iteration_dir(i):
            return os.path.join(t.root, "runs", f"iter_{i:04d}")
        t.iteration_dir = iteration_dir

        def runs_dir():
            return os.path.join(t.root, "runs")
        t.runs_dir = runs_dir

        def dreams_dir():
            return os.path.join(t.root, "dreams")
        t.dreams_dir = dreams_dir
        return t, node_dir

    def test_round_recorded_posts_message_with_lessons(self):
        srv = StubServer(honcho_routes())
        try:
            t, node_dir = self._task_with_attempt(srv.url, lessons=[{"lesson": "tiling helps", "kind": "procedural"}])
            ctx = MR.MemoryContext(t)
            ctx.on_event("round_recorded", iteration=1, round=1,
                        results=[{"cell": "b00a00", "score": 0.9, "fail_class": "ok"}], best=0.9)
            msgs = [r for r in srv.requests if r["path"].endswith("/messages")]
            self.assertEqual(len(msgs), 1)
            content = msgs[0]["body"]["messages"][0]["content"]
            self.assertIn("b00a00", content)
            self.assertIn("tiling helps", content)
        finally:
            srv.stop()

    def test_on_event_never_raises_when_backend_down(self):
        t, node_dir = self._task_with_attempt("http://127.0.0.1:1", lessons=[{"lesson": "x"}])
        ctx = MR.MemoryContext(t)
        try:
            ctx.on_event("round_recorded", iteration=1, round=1,
                        results=[{"cell": "b00a00", "score": 0.9, "fail_class": "ok"}], best=0.9)
            ctx.on_event("iteration_frozen", iteration=1, manifest={"policy_version": "baseline", "probes": 1})
            ctx.on_event("run_done", completed_iterations=1, cost={})
            ctx.on_event("revision_accepted", iteration=1, version="v1", V=0.5, disqualified=None)
            ctx.on_event("totally_unknown_event", foo="bar")
        except Exception as e:  # noqa: BLE001
            self.fail(f"on_event raised {type(e).__name__}: {e}")
        # the failure must be visible in the run log, not swallowed silently
        with open(t.log_file(), "r", encoding="utf-8") as f:
            log = f.read()
        self.assertIn("memory_warning", log)

    def test_iteration_frozen_distills_conclusions_and_dedupes(self):
        srv = StubServer(honcho_routes())
        try:
            t, node_dir = self._task_with_attempt(srv.url, lessons=[{"lesson": "tiling helps a lot here",
                                                                      "kind": "procedural", "applies_when": "wide grids"}])
            ctx = MR.MemoryContext(t)
            ctx.on_event("iteration_frozen", iteration=1, manifest={"policy_version": "baseline", "probes": 1,
                                                                    "rounds": 1, "best_score": 0.9,
                                                                    "baseline_score": 0.5, "stop_reason": "empty_batch"})
            created = [r for r in srv.requests if r["path"] == "/v3/workspaces/ws/conclusions" and r["method"] == "POST"]
            self.assertEqual(len(created), 1)
            self.assertEqual(len(created[0]["body"]["conclusions"]), 1)
        finally:
            srv.stop()

    def test_iteration_frozen_skips_known_conclusion(self):
        existing = [{"content": "[procedural] tiling helps a lot here (applies when: wide grids) — task: selftest"}]
        srv = StubServer(honcho_routes(conclusions_by_query={"tiling helps": existing}))
        try:
            t, node_dir = self._task_with_attempt(srv.url, lessons=[{"lesson": "tiling helps a lot here",
                                                                      "kind": "procedural", "applies_when": "wide grids"}])
            ctx = MR.MemoryContext(t)
            ctx.on_event("iteration_frozen", iteration=1, manifest={"policy_version": "baseline"})
            created = [r for r in srv.requests if r["path"] == "/v3/workspaces/ws/conclusions" and r["method"] == "POST"]
            self.assertEqual(created, [])   # deduped away: already known
        finally:
            srv.stop()

    def test_distill_conclusions_capped_at_max_lessons(self):
        """Nit (independent review, 2026-10-26): more candidate lessons than MAX_LESSONS_DISTILLED
        must not turn into unbounded Honcho traffic — the rest are skipped with one warning."""
        srv = StubServer(honcho_routes())
        try:
            t, _ = self._task_with_attempt(srv.url)
            ctx = MR.MemoryContext(t)
            many = [{"lesson": _random_lesson_text(i), "kind": "factual"}
                   for i in range(MR.MAX_LESSONS_DISTILLED + 10)]
            created = ctx._distill_conclusions(many)
            queries = [r for r in srv.requests if r["path"] == "/v3/workspaces/ws/conclusions/query"]
            self.assertLessEqual(len(queries), MR.MAX_LESSONS_DISTILLED)
            self.assertEqual(created, MR.MAX_LESSONS_DISTILLED)
            with open(t.log_file(), "r", encoding="utf-8") as f:
                log = f.read()
            self.assertIn("capped at", log)
        finally:
            srv.stop()

    def test_distill_conclusions_bounded_by_time_budget(self):
        """A slow-but-reachable Honcho (one query per candidate lesson) must not block
        `dreamrsi step` indefinitely — the remaining lessons are skipped with one warning."""
        srv = StubServer(honcho_routes(query_delay=0.2))
        try:
            t, _ = self._task_with_attempt(srv.url)
            ctx = MR.MemoryContext(t)
            MR.MAX_DISTILL_SECONDS, saved = 0.3, MR.MAX_DISTILL_SECONDS
            try:
                many = [{"lesson": _random_lesson_text(i), "kind": "factual"} for i in range(10)]
                ctx._distill_conclusions(many)
            finally:
                MR.MAX_DISTILL_SECONDS = saved
            queries = [r for r in srv.requests if r["path"] == "/v3/workspaces/ws/conclusions/query"]
            self.assertLess(len(queries), 10, "time budget should have cut the loop short")
            with open(t.log_file(), "r", encoding="utf-8") as f:
                log = f.read()
            self.assertIn("time budget", log)
        finally:
            srv.stop()


# ---------------------------------------------------------------------------- wiki page write + index
class TestWikiPageWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.project = os.path.join(self.tmp, "wikiproj")
        os.makedirs(os.path.join(self.project, "wiki"), exist_ok=True)
        os.makedirs(os.path.join(self.project, "raw"), exist_ok=True)
        with open(os.path.join(self.project, "schema.md"), "w") as f:
            f.write("# schema")

    def tearDown(self):
        rmtree(self.tmp)

    def _cfg(self, index_heading=None):
        class Cfg:
            pages_dir = "wiki/synthesis"
            frontmatter_extra = {}
        c = Cfg()
        c.index_heading = index_heading
        return c

    def test_writes_under_wiki_never_raw(self):
        srv = StubServer(wiki_routes(self.project))
        try:
            wc = M.LLMWikiMemory(_fake_cfg(srv.url))
            res = MR.write_wiki_page(wc, self.project, self.project, "dream-rsi-selftest", "Dream-RSI run",
                                     "# Dream-RSI run\n\nbody", self._cfg())
            self.assertTrue(res["path"].startswith(os.path.join(self.project, "wiki")))
            self.assertFalse(res["path"].startswith(os.path.join(self.project, "raw")))
            with open(res["path"]) as f:
                text = f.read()
            self.assertIn("type: \"dream-rsi-run\"", text)
            self.assertIn("body", text)
        finally:
            srv.stop()

    def test_index_insertion_is_idempotent(self):
        srv = StubServer(wiki_routes(self.project))
        try:
            wc = M.LLMWikiMemory(_fake_cfg(srv.url))
            cfg = self._cfg(index_heading="Dream-RSI runs")
            MR.write_wiki_page(wc, self.project, self.project, "dream-rsi-selftest", "Dream-RSI run", "body", cfg)
            MR.write_wiki_page(wc, self.project, self.project, "dream-rsi-selftest", "Dream-RSI run", "body v2", cfg)
            with open(os.path.join(self.project, "wiki", "index.md")) as f:
                index = f.read()
            self.assertEqual(index.count("[[dream-rsi-selftest]]"), 1)
            self.assertIn("## Dream-RSI runs", index)
        finally:
            srv.stop()

    def test_created_timestamp_preserved_on_update(self):
        srv = StubServer(wiki_routes(self.project))
        try:
            wc = M.LLMWikiMemory(_fake_cfg(srv.url))
            cfg = self._cfg()
            r1 = MR.write_wiki_page(wc, self.project, self.project, "dream-rsi-selftest", "T", "v1", cfg)
            with open(r1["path"]) as f:
                first = f.read()
            created_line = next(l for l in first.splitlines() if l.startswith("created:"))
            r2 = MR.write_wiki_page(wc, self.project, self.project, "dream-rsi-selftest", "T", "v2", cfg)
            with open(r2["path"]) as f:
                second = f.read()
            self.assertIn(created_line, second)
        finally:
            srv.stop()


def _fake_cfg(base_url):
    class Cfg:
        wiki_base_url = base_url
        timeout_sec = 5.0
    return Cfg()


if __name__ == "__main__":
    unittest.main()
