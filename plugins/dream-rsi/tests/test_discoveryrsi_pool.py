"""Mixed worker pool for discovery_rsi (docs/DISCOVERY-RSI.md): pool parsing/expansion delegated
to ``dream_rsi.workers`` verbatim, per-cell round-robin assignment (mirrors ``rollout.
materialize_batch``), harness-aware model resolution, and Critique's best-effort avoidance of a
reviewer sharing a harness with either hypothesis's author."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore
from discovery_rsi import state as S
from dream_rsi import workers as W


def _make_task(agent=None, **extra):
    root = tempfile.mkdtemp(prefix="discoveryrsi-pool-")
    run_dir = os.path.join(root, ".discovery-rsi")
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "question.md"), "w") as f:
        f.write("q\n")
    data = {"name": "t", "agent": agent or {"worker": "mock"}, **extra}
    with open(os.path.join(run_dir, "task.json"), "w") as f:
        json.dump(data, f)
    return Task.load(run_dir), root


class TestWorkerPoolConfig(unittest.TestCase):
    def test_mock_bypasses_availability_check(self):
        task, root = _make_task(agent={"worker": "mock"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.assertEqual(task.worker_pool(), [("mock", 1)])

    def test_expanded_forced_to_claude_outside_headless_engine(self):
        task, root = _make_task(agent={"worker": "agy,codex"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.assertEqual(task.data["agent"]["engine"], "subagents")
        self.assertEqual(task.worker_pool_expanded(), ["claude"])

    def test_expanded_uses_pool_when_engine_headless(self):
        task, root = _make_task(agent={"worker": "agy,codex", "engine": "headless"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with mock.patch("dream_rsi.workers.worker_available", side_effect=lambda w: w in {"agy", "codex"}):
            expanded = task.worker_pool_expanded()
        self.assertEqual(sorted(set(expanded)), ["agy", "codex"])

    def test_unknown_worker_rejected_at_load(self):
        from discovery_rsi.config import ConfigError
        root = tempfile.mkdtemp(prefix="discoveryrsi-pool-")
        run_dir = os.path.join(root, ".discovery-rsi")
        os.makedirs(run_dir)
        open(os.path.join(run_dir, "question.md"), "w").write("q\n")
        json.dump({"name": "t", "agent": {"worker": "not-a-real-worker"}}, open(os.path.join(run_dir, "task.json"), "w"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with self.assertRaises(ConfigError):
            Task.load(run_dir)

    def test_role_model_per_harness_with_fallback(self):
        task, root = _make_task(agent={"worker": "agy"})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.assertEqual(task.role_model("lead", harness="agy"), "gemini-4-argon-high")
        self.assertEqual(task.role_model("generation", harness="agy"), "gemini-3.8-flash-high")
        # no agent.worker_models entry for "codex" -> falls back to roles.<role>.model
        self.assertEqual(task.role_model("lead", harness="codex"), "gemini-4-argon-high")

    def test_role_model_explicit_worker_models_override(self):
        task, root = _make_task(agent={"worker": "agy", "worker_models": {"codex": {"lead": "o3"}}})
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.assertEqual(task.role_model("lead", harness="codex"), "o3")


class TestPickAvoidance(unittest.TestCase):
    def test_plain_round_robin_without_avoid(self):
        pool = ["agy", "codex", "agy", "codex"]
        self.assertEqual([S._pick(pool, i) for i in range(4)], ["agy", "codex", "agy", "codex"])

    def test_avoids_author_harness_when_pool_allows(self):
        pool = ["agy", "codex", "claude"]
        # index 0 would plainly pick "agy"; avoid it -> next candidate not in avoid set
        self.assertEqual(S._pick(pool, 0, avoid=("agy",)), "codex")

    def test_avoids_both_authors_when_possible(self):
        pool = ["agy", "codex", "claude"]
        self.assertEqual(S._pick(pool, 0, avoid=("agy", "codex")), "claude")

    def test_falls_back_to_plain_pick_when_avoidance_impossible(self):
        pool = ["agy", "codex"]
        # avoid set covers the whole pool: no candidate can dodge it, so the plain pick is kept
        self.assertEqual(S._pick(pool, 0, avoid=("agy", "codex")), "agy")

    def test_single_harness_pool_never_tries_to_avoid(self):
        pool = ["claude"]
        self.assertEqual(S._pick(pool, 3, avoid=("claude",)), "claude")


def _write_fake_binary(fakebin: str, name: str) -> None:
    """A stub CLI that locates the "Write **only** <path>.json" instruction in its own argv (works
    for both agy's ``-p <prompt>`` and codex's trailing-positional-prompt shapes) and writes a
    schema-valid stub matching the cell's role (inferred from the output filename, which always
    embeds the substep name -- lead/develop/critique/progress/compile/editor)."""
    path = os.path.join(fakebin, name)
    with open(path, "w") as f:
        f.write(f"""#!/usr/bin/env python3
import json, os, re, sys
argv_text = " ".join(sys.argv[1:])
m = re.search(r'Write \\*\\*only\\*\\* (\\S+\\.json)', argv_text)
if not m:
    print(json.dumps({{"conversation_id": "fake", "status": "FAILED", "response": "no output path", "num_turns": 1}}))
    sys.exit(0)
out_path = m.group(1)
base = out_path.lower()
if "lead" in base:
    out = {{"directions": [
        {{"operation": "generate", "parents": [], "assignment": "generation", "brief": "d1"}},
        {{"operation": "generate", "parents": [], "assignment": "generation", "brief": "d2"}},
    ], "rationale": "fake"}}
elif "critique" in base:
    out = {{"outcome": "a", "rubric": {{"importance": 3}}, "design_flaw": "none", "rationale": "fake"}}
elif "progress" in base:
    out = {{"judgment": "progress", "rationale": "fake"}}
elif "compile" in base:
    out = {{"population_or_system": "fake", "comparison": "fake", "discriminating_outcomes": {{}},
           "alternative_explanations": [], "inputs": {{}}, "environment": {{}},
           "required_outputs": ["fake"], "verification": ["fake"], "unavailable_dependencies": []}}
elif "editor" in base:
    out = {{"patches": [], "rationale": "fake: no changes"}}
else:
    out = {{"claim": "fake claim via {name} " + out_path, "investigation_plan": "fake plan",
           "decision_criteria": {{"support": "s", "weaken": "w", "unclear": "u"}},
           "alternative_explanations": ["alt"], "evidence": []}}
with open(out_path, "w") as fh:
    json.dump(out, fh)
print(json.dumps({{"conversation_id": "fake-{name}", "status": "SUCCESS", "response": "ok", "num_turns": 1,
                  "usage": {{"input_tokens": 1}}}}))
""")
    os.chmod(path, 0o755)


class TestMixedPoolEndToEnd(unittest.TestCase):
    """Real pool resolution + real subprocess execution (fake ``agy``/``codex`` on PATH), no mock
    worker involved -- exercises the full stamped-harness path: recall peer, model resolution,
    node/contribution recording, and the per-harness report table."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="discoveryrsi-poolcli-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.fakebin = os.path.join(self.tmp, "bin")
        os.makedirs(self.fakebin, exist_ok=True)
        _write_fake_binary(self.fakebin, "agy")
        _write_fake_binary(self.fakebin, "codex")

    def _run(self):
        root = os.path.join(self.tmp, "run", ".discovery-rsi")
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, "question.md"), "w") as f:
            f.write("does mixing harnesses work?\n")
        data = {"name": "poolcli", "rounds": 1, "fanout": 2, "critique_pairs": 1, "max_cycles": 1,
                "agent": {"worker": "agy,codex"}, "harness_replay": {"enabled": False},
                "memory": {"honcho": {"enabled": False}, "llm_wiki": {"enabled": False},
                          "cognee": {"enabled": False}, "recall": {"max_chars": 0}}}
        with open(os.path.join(root, "task.json"), "w") as f:
            json.dump(data, f)
        task = Task.load(root)
        env = {**os.environ, "PATH": self.fakebin + os.pathsep + os.environ.get("PATH", ""),
              "DREAMRSI_NO_MEMORY": "1"}
        with mock.patch.dict(os.environ, env, clear=True):
            from discovery_rsi.engines import run_headless
            action = run_headless(task, max_steps=500, quiet=True)
        return task, action

    def test_cells_split_across_both_harnesses(self):
        task, action = self._run()
        self.assertEqual(action["action"], "done")
        store = RecordStore(task)
        harnesses = {n.cli_harness for n in store.nodes().values()}
        self.assertEqual(harnesses, {"agy", "codex"})
        model = {n.cli_harness: n.model for n in store.nodes().values()}
        self.assertTrue(all(model.values()))  # every node got a resolved model, not None/""

    def test_report_has_per_harness_table(self):
        task, action = self._run()
        report = action["report"]
        self.assertIn("| harness | contributions | accepted hypotheses | credit share |", report)
        self.assertIn("| agy ", report)
        self.assertIn("| codex ", report)

    def test_contributions_carry_cli_harness(self):
        task, _ = self._run()
        store = RecordStore(task)
        contribs = [c for c in store.contributions() if c.contribution_type == "proposal"]
        self.assertEqual({c.cli_harness for c in contribs}, {"agy", "codex"})


if __name__ == "__main__":
    unittest.main()
