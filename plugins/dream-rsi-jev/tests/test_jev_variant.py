"""Dream-RSI + Jev variant tests (mock client; no network)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
MAIN = os.path.join(os.path.dirname(PLUGIN), "dream-rsi")
sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
sys.path.insert(0, os.path.join(MAIN, "scripts"))
os.environ["DREAMRSI_JEV_MOCK"] = "1"

from dream_rsi.config import Task  # noqa: E402
from dream_rsi.engines import MockEngine  # noqa: E402
from dream_rsi.evaluate import evaluate_node  # noqa: E402
from dream_rsi.tree import read_json  # noqa: E402
from dream_rsi_jev import client as C  # noqa: E402
from dream_rsi_jev.cli import main as jev_main  # noqa: E402
from dream_rsi_jev import judge as J  # noqa: E402
from dream_rsi_jev import candidate_screen as CS  # noqa: E402

DREAMRSI = os.path.join(MAIN, "bin", "dreamrsi")
JEV = os.path.join(PLUGIN, "bin", "dreamrsi-jev")


def _init_toy(tmp, workers=4, rounds=2, revisions=2):
    root = os.path.join(tmp, ".dream-rsi")
    subprocess.run([DREAMRSI, "--root", root, "init", "--from-example", "toy-task", "--engine", "mock",
                    "--workers", str(workers), "--rounds", str(rounds), "--revisions", str(revisions)], check=True, capture_output=True)
    subprocess.run([JEV, "--root", root, "init"], check=True, capture_output=True, env={**os.environ, "DREAMRSI_JEV_MOCK": "1"})
    return root


def _set(root, path, value):
    p = os.path.join(root, "task.json"); d = json.load(open(p))
    cur = d
    for k in path[:-1]:
        cur = cur.setdefault(k, {})
    cur[path[-1]] = value
    json.dump(d, open(p, "w"), indent=2)


class TestMockClient(unittest.TestCase):
    def test_deterministic_and_shapes(self):
        c = C.MockJevClient()
        q = {"a": C.noul("q?"), "b": C.choice("which?", {"x": None, "y": None, "z": None}), "s": C.score("how?", ["lo", "mid", "hi"])}
        a1 = c.ask({"t": 1}, q); a2 = C.MockJevClient().ask({"t": 1}, q)
        self.assertEqual(a1, a2)
        self.assertTrue(0 <= a1["a"]["noul"] <= 1)
        self.assertIn(a1["b"]["choice"], ("x", "y", "z"))
        self.assertAlmostEqual(sum(a1["b"]["probabilities"].values()), 1.0, places=2)
        self.assertAlmostEqual(sum(a1["s"]["probabilities"].values()), 1.0, places=2)
        self.assertTrue(0 <= C.expected_unit(a1["s"]) <= 1)

    def test_get_client_auto_mock_without_key(self):
        saved = {k: os.environ.pop(k, None) for k in ("TYPESAFE_API_KEY", "DREAMRSI_JEV_MOCK")}
        try:
            if C.api_key():
                self.skipTest("a TypeSafe key is configured on this machine")
            self.assertTrue(C.get_client(None, {"mock": None}).is_mock)
            with self.assertRaises(C.JevError):
                C.get_client(None, {"mock": False})
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v

    def test_score_level_bounds(self):
        with self.assertRaises(C.JevError):
            C.score("x", ["only one"])


class TestHooksEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jev-")
        self.root = _init_toy(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, iterations=1):
        subprocess.run([DREAMRSI, "--root", self.root, "run", "--engine", "mock", "--iterations", str(iterations), "--quiet"],
                       check=True, capture_output=True, env={**os.environ, "DREAMRSI_JEV_MOCK": "1"})
        return json.load(open(os.path.join(self.root, "runs", "iter_0001", "tree.json")))["nodes"]

    def test_nodes_carry_jev_observations_and_no_warnings(self):
        nodes = self._run()
        self.assertGreater(len(nodes), 0)
        for n in nodes:
            j = n["metrics"].get("jev", {})
            self.assertIn("p_beats_parent", j)
            self.assertIn("novelty_p", j)
            self.assertTrue(any(t.startswith("mechanism:") for t in n["tags"]))
        log = open(os.path.join(self.root, "log.jsonl")).read()
        self.assertNotIn("extension_warning", log)
        fb = open(os.path.join(self.root, "dreams", "iter_0001", "v0", "feedback.md")).read()
        self.assertIn("Jev diagnosis", fb)
        v1 = read_json(os.path.join(self.root, "dreams", "iter_0001", "v1", "score.json"))
        self.assertTrue(any("jev candidate screen" in s for s in v1.get("screen_notes", [])))

    def test_speculative_screening_toggle(self):
        _set(self.root, ["jev", "features", "speculative", "min_p"], 0.99)   # screen almost everything
        nodes = self._run()
        screened = [n for n in nodes if n["fail_class"] == "screened"]
        self.assertGreater(len(screened), 0)
        self.assertTrue(all(n["score"] is None and "jev:screened" in n["tags"] for n in screened))
        # toggle off -> a fresh run has no screened nodes
        shutil.rmtree(os.path.join(self.root, "runs")); shutil.rmtree(os.path.join(self.root, "dreams")); os.unlink(os.path.join(self.root, "state.json"))
        subprocess.run([JEV, "--root", self.root, "toggle", "screening", "off"], check=True, capture_output=True)
        cfg = json.load(open(os.path.join(self.root, "task.json")))
        self.assertFalse(cfg["jev"]["features"]["speculative"]["enabled"])
        nodes = self._run()
        self.assertEqual([n for n in nodes if n["fail_class"] == "screened"], [])
        self.assertTrue(all("p_beats_parent" not in n["metrics"].get("jev", {}) for n in nodes))

    def test_duplicate_screening_respects_budget(self):
        _set(self.root, ["jev", "features", "novelty", "duplicate_threshold"], 0.99)   # everything with a prior is a duplicate
        _set(self.root, ["jev", "features", "speculative", "enabled"], False)
        nodes = self._run()
        dups = [n for n in nodes if n["fail_class"] == "duplicate"]
        self.assertGreater(len(dups), 0)
        self.assertTrue(all("jev:duplicate" in n["tags"] for n in dups))
        # screening budget: at most half of each round's batch (W=4 -> 2) is skipped; the rest are evaluated
        by_round = {}
        for n in nodes:
            by_round.setdefault(n["round"], []).append(n)
        for r, ns in by_round.items():
            self.assertLessEqual(sum(n["fail_class"] == "duplicate" for n in ns), len(ns) // 2, f"round {r}")
            self.assertGreaterEqual(sum(n["score"] is not None for n in ns), 1)

    def test_disable_restores_plain_loop(self):
        subprocess.run([JEV, "--root", self.root, "disable"], check=True, capture_output=True)
        nodes = self._run()
        self.assertTrue(all("jev" not in n["metrics"] for n in nodes))
        cfg = json.load(open(os.path.join(self.root, "task.json")))
        self.assertEqual(cfg["extensions"]["screeners"], [])

    def test_failure_triage_on_failed_attempt(self):
        task = Task.load(self.root)
        r = json.loads(subprocess.run([DREAMRSI, "--root", self.root, "step"], capture_output=True, text=True).stdout)
        cell = r["cells"][0]
        with open(os.path.join(cell["node_dir"], "solution.py"), "w") as f:
            f.write("import json\nraise RuntimeError('boom: index out of range in loop')\n")
        with open(os.path.join(cell["node_dir"], "proposal.md"), "w") as f:
            f.write("# attempt\n\nTry a different loop bound.\n")
        _set(self.root, ["jev", "features", "speculative", "enabled"], False)
        task = Task.load(self.root)
        v = evaluate_node(task, cell["node_dir"])
        j = v["metrics"]["jev"]
        self.assertIn("failure", j)
        self.assertIn("repairable_p", j["failure"])
        self.assertIn(v["fail_class"], ("compile", "runtime", "invalid", "timeout", "env"))
        self.assertTrue(any(t in ("jev:repairable", "jev:hard") for t in v["tags"]))


class TestJudge(unittest.TestCase):
    def test_judge_example_baseline(self):
        tmp = tempfile.mkdtemp(prefix="jev-judge-")
        root = os.path.join(tmp, ".dream-rsi")
        p = subprocess.run([JEV, "--root", root, "init", "--from-example", "jev-judge-task", "--engine", "mock"],
                           capture_output=True, text=True, env={**os.environ, "DREAMRSI_JEV_MOCK": "1"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        v = read_json(os.path.join(root, "baseline", "eval", "score.json"))
        self.assertEqual(v["fail_class"], "ok")
        self.assertTrue(0.0 <= v["raw_score"] <= 1.0)
        dims = v["metrics"]["jev"]["judge"]["dimensions"]
        self.assertEqual(set(dims), {"idempotency", "failure_modes", "operability", "concision"})
        task = Task.load(root)
        self.assertIn("dreamrsi-jev-judge", task["evaluate"])
        # missing artifact -> no_artifact
        nd = os.path.join(tmp, "b00a00"); os.makedirs(nd)
        out = J.judge(task, nd)
        self.assertEqual(out["fail_class"], "no_artifact")
        shutil.rmtree(tmp, ignore_errors=True)


class TestCandidateScreen(unittest.TestCase):
    def test_warn_and_reject_modes(self):
        tmp = tempfile.mkdtemp(prefix="jev-cs-")
        root = _init_toy(tmp)
        task = Task.load(root)
        src = open(os.path.join(MAIN, "templates", "policy_baseline.py")).read()
        r = CS.screen_candidate(task, 1, 1, src)
        self.assertFalse(r["reject"]); self.assertTrue(r["notes"]); self.assertEqual(set(r["checks"]), set(CS.CHECKS))
        _set(root, ["jev", "features", "candidate_screen", "mode"], "reject")
        _set(root, ["jev", "features", "candidate_screen", "reject_threshold"], 0.0)
        task = Task.load(root)
        r = CS.screen_candidate(task, 1, 1, src)
        self.assertTrue(r["reject"])
        shutil.rmtree(tmp, ignore_errors=True)


class TestCli(unittest.TestCase):
    def test_status_and_doctor_offline(self):
        tmp = tempfile.mkdtemp(prefix="jev-cli-")
        root = _init_toy(tmp)
        p = subprocess.run([JEV, "--root", root, "status"], capture_output=True, text=True, env={**os.environ, "DREAMRSI_JEV_MOCK": "1"})
        st = json.loads(p.stdout)
        self.assertTrue(st["enabled"]); self.assertEqual(st["client"], "mock"); self.assertTrue(st["features"]["speculative"])
        p = subprocess.run([JEV, "doctor", "--offline"], capture_output=True, text=True)
        self.assertIn("api_key", json.loads(p.stdout))
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class TestSelfDiscoveredImprovements(unittest.TestCase):
    def test_judge_confidence_weighting_records_both_composites(self):
        tmp = tempfile.mkdtemp(prefix="jev-judge2-")
        root = os.path.join(tmp, ".dream-rsi")
        subprocess.run([JEV, "--root", root, "init", "--from-example", "jev-judge-task", "--engine", "mock"],
                       check=True, capture_output=True, env={**os.environ, "DREAMRSI_JEV_MOCK": "1"})
        v = read_json(os.path.join(root, "baseline", "eval", "score.json"))
        j = v["metrics"]["jev"]["judge"]
        self.assertIn("composite_unweighted", j); self.assertEqual(j["confidence_floor"], 0.35)
        for d in j["dimensions"].values():
            self.assertLessEqual(d["effective_weight"], d["weight"]); self.assertGreaterEqual(d["effective_weight"], 0.35 * d["weight"] - 1e-9)
        shutil.rmtree(tmp, ignore_errors=True)

    def test_diagnosis_skips_single_round_worlds_and_ledger_logged(self):
        tmp = tempfile.mkdtemp(prefix="jev-diag-")
        root = _init_toy(tmp, workers=2, rounds=1, revisions=2)      # 1-round worlds (3 roots, W=2 -> 2 rounds actually)
        _set(root, ["jev", "features", "diagnosis", "min_rounds"], 5)
        subprocess.run([DREAMRSI, "--root", root, "run", "--engine", "mock", "--iterations", "1", "--quiet"],
                       check=True, capture_output=True, env={**os.environ, "DREAMRSI_JEV_MOCK": "1"})
        fb = open(os.path.join(root, "dreams", "iter_0001", "v0", "feedback.md")).read()
        self.assertIn("skipped:", fb)
        shutil.rmtree(tmp, ignore_errors=True)

    def test_triage_provenance_field(self):
        tmp = tempfile.mkdtemp(prefix="jev-prov-")
        root = _init_toy(tmp)
        r = json.loads(subprocess.run([DREAMRSI, "--root", root, "step"], capture_output=True, text=True).stdout)
        cell = r["cells"][0]
        open(os.path.join(cell["node_dir"], "solution.py"), "w").write("raise RuntimeError('boom')\n")
        open(os.path.join(cell["node_dir"], "proposal.md"), "w").write("# x\n\nsomething new\n")
        _set(root, ["jev", "features", "speculative", "enabled"], False)
        v = evaluate_node(Task.load(root), cell["node_dir"])
        self.assertEqual(v["metrics"]["jev"]["failure"]["harness_fail_class"], "runtime")
        shutil.rmtree(tmp, ignore_errors=True)


class TestSelfRunIterations3And4(unittest.TestCase):
    """Improvements discovered by iterations 3–4 of the 2026-09-21 self-run."""

    def test_diagnosis_state_reads_nested_repairable_p(self):
        from dream_rsi_jev import feedback as F
        world = {"trail": [{"round": 1, "batch": ["b00a00"], "revealed": ["b00a00"], "best_after": None}],
                 "world_size": 1, "world_best": None, "stop_reason": "max_rounds", "revealed_n": 1}
        tree = {"nodes": [{"id": "b00a00", "score": None, "fail_class": "runtime",
                           "metrics": {"jev": {"failure": {"repairable_p": 0.7, "fail_class": "runtime"}}}}]}
        st = F._trajectory_state(world, tree, 3)
        self.assertEqual(st["rounds"][0]["revealed"][0]["repairable_p"], 0.7)   # was always None before the fix
        tree["nodes"][0]["metrics"] = {"jev": {"repairable_p": 0.2}}
        self.assertEqual(F._trajectory_state(world, tree, 3)["rounds"][0]["revealed"][0]["repairable_p"], 0.2)

    def test_prior_digests_are_tiered_and_confidence_gated(self):
        from dream_rsi_jev.context import prior_digests, prior_proposals
        tmp = tempfile.mkdtemp(prefix="jev-digest-")
        root = _init_toy(tmp)
        task = Task.load(root)
        att = os.path.join(root, "runs", "iter_0001", "attempts")
        confs = {0: 0.24, 1: 0.39, 2: 0.9, 3: 0.95, 4: 0.46, 5: 0.52, 6: 0.8, 7: 0.7, 8: None, 9: 0.9, 10: 0.9, 11: 0.9}
        for i in range(12):
            d = os.path.join(att, f"b{i:02d}a00"); os.makedirs(os.path.join(d, "eval"), exist_ok=True)
            open(os.path.join(d, "proposal.md"), "w").write(f"# proposal {i}\n\n" + ("idea %d words " % i) * 200)
            json.dump({"score": i / 10}, open(os.path.join(d, "eval", "score.json"), "w"))
            if confs[i] is not None:
                json.dump({"mechanism": "algorithm", "mechanism_confidence": confs[i]}, open(os.path.join(d, "eval", "jev_novelty.json"), "w"))
        node = os.path.join(att, "b12a00"); os.makedirs(node, exist_ok=True)
        full = prior_proposals(task, node, 12, 1200)
        tiered = prior_digests(task, node, 12, 1200, full_detail_n=4, digest_chars=200, min_mechanism_confidence=0.5)
        self.assertEqual(len(tiered), len(full))                         # nothing dropped (baseline + 12)
        self.assertEqual([x["id"] for x in tiered], [x["id"] for x in full])
        self.assertEqual([x["proposal"] for x in tiered[-4:]], [x["proposal"] for x in full[-4:]])   # newest 4 in full
        digests = [x for x in tiered[:-4] if x.get("digest")]
        self.assertTrue(all(len(x["proposal"]) <= 240 for x in digests))
        by_id = {x["id"]: x for x in tiered}
        for i, c in confs.items():
            item = by_id[f"iter_0001/attempts/b{i:02d}a00"]
            if i >= 8:
                continue                                                  # in the full-detail tier
            if c is None:
                self.assertFalse(item.get("digest"))                      # no cached judgment: full excerpt kept
            elif c >= 0.5:
                self.assertTrue(item["proposal"].startswith("[algorithm] "))
            else:
                self.assertFalse(item["proposal"].startswith("["))       # coin-flip tag dropped
        self.assertLess(sum(len(x["proposal"]) for x in tiered), 0.6 * sum(len(x["proposal"]) for x in full))
        shutil.rmtree(tmp, ignore_errors=True)
