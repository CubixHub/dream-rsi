"""Unit tests for dream_rsi.evaluate (SPEC S3/S4: running the user's evaluator and normalizing it)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from dream_rsi.config import Task
from dream_rsi.tree import atomic_write_json
from dream_rsi.evaluate import evaluate_node, artifact_hash


def make_task(tmpdir, evaluate_cmd, eval_timeout_sec=5, score_direction="max", score_scale=1.0):
    root = os.path.join(tmpdir, ".dream-rsi")
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "problem.md"), "w") as f:
        f.write("toy problem\n")
    data = {
        "name": "t", "problem_file": "problem.md", "eval_program": "solution.py",
        "evaluate": evaluate_cmd, "eval_timeout_sec": eval_timeout_sec,
        "score_direction": score_direction, "score_scale": score_scale, "baseline_dir": "baseline",
        "workers": 1, "rounds_k1": 1, "replay_rounds_k2": 1, "revisions_m": 1, "candidates_per_revision": 1,
        "beta1": 0.01, "beta2": 0.005, "beta_sweep": [0.0], "pareto_lambda": 0.5,
        "selection": {"metric": "eq1"}, "grid": {"hard_max_branch_count": 2, "hard_max_refine_count": 2},
        "policy_config": {}, "policy_limits": {"wall_sec": 5, "cpu_sec": 5, "mem_mb": 256},
        "agent": {"engine": "mock", "model": "sonnet", "developer_model": "sonnet"},
        "directions": [], "history_dirs": [],
    }
    atomic_write_json(os.path.join(root, "task.json"), data)
    return Task.load(root)


class TestEvaluateNode(unittest.TestCase):
    def test_missing_artifact_is_no_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = make_task(tmp, "python3 evaluate.py {node_dir}")
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            v = evaluate_node(task, node_dir)
            self.assertEqual(v["fail_class"], "no_artifact")
            self.assertFalse(v["evaluated"])
            self.assertIsNone(v["raw_score"])
            self.assertIsNone(v["canonical"])
            with open(os.path.join(node_dir, "eval", "score.json")) as f:
                score_json = json.load(f)
            self.assertEqual(score_json["fail_class"], "no_artifact")

    def test_evaluator_writes_score_json_directly(self):
        with tempfile.TemporaryDirectory() as tmp:
            evaluator = os.path.join(tmp, "evaluate.py")
            with open(evaluator, "w") as f:
                f.write(
                    "import json, os, sys\n"
                    "node_dir = sys.argv[1]\n"
                    "os.makedirs(os.path.join(node_dir, 'eval'), exist_ok=True)\n"
                    "with open(os.path.join(node_dir, 'eval', 'score.json'), 'w') as fh:\n"
                    "    json.dump({'score': 4.2, 'valid': True, 'fail_class': 'ok'}, fh)\n"
                )
            task = make_task(tmp, f"python3 {evaluator} {{node_dir}}")
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            with open(os.path.join(node_dir, "solution.py"), "w") as f:
                f.write("pass\n")
            v = evaluate_node(task, node_dir)
            self.assertEqual(v["raw_score"], 4.2)
            self.assertEqual(v["canonical"], 4.2)
            self.assertEqual(v["fail_class"], "ok")
            self.assertTrue(v["valid"])

    def test_evaluator_printing_json_to_stdout_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            evaluator = os.path.join(tmp, "evaluate.py")
            with open(evaluator, "w") as f:
                f.write(
                    "import json\n"
                    "print(json.dumps({'score': 7.5, 'valid': True, 'fail_class': 'ok'}))\n"
                )
            task = make_task(tmp, f"python3 {evaluator} {{node_dir}}")
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            with open(os.path.join(node_dir, "solution.py"), "w") as f:
                f.write("pass\n")
            v = evaluate_node(task, node_dir)
            self.assertEqual(v["raw_score"], 7.5)
            self.assertEqual(v["canonical"], 7.5)
            self.assertEqual(v["fail_class"], "ok")
            # the harness must have captured it from stdout into eval/score.json itself
            with open(os.path.join(node_dir, "eval", "score.json")) as f:
                score_json = json.load(f)
            self.assertEqual(score_json["raw_score"], 7.5)

    def test_timeout_is_reported_as_timeout_fail_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            evaluator = os.path.join(tmp, "evaluate.py")
            with open(evaluator, "w") as f:
                f.write("import time\ntime.sleep(5)\n")
            task = make_task(tmp, f"python3 {evaluator} {{node_dir}}", eval_timeout_sec=1)
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            with open(os.path.join(node_dir, "solution.py"), "w") as f:
                f.write("pass\n")
            v = evaluate_node(task, node_dir)
            self.assertEqual(v["fail_class"], "timeout")
            self.assertTrue(v["evaluated"])
            self.assertIsNone(v["raw_score"])

    def test_score_direction_min_negates_canonical_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            evaluator = os.path.join(tmp, "evaluate.py")
            with open(evaluator, "w") as f:
                f.write(
                    "import json\n"
                    "print(json.dumps({'score': 3.0, 'valid': True, 'fail_class': 'ok'}))\n"
                )
            task = make_task(tmp, f"python3 {evaluator} {{node_dir}}", score_direction="min", score_scale=2.0)
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            with open(os.path.join(node_dir, "solution.py"), "w") as f:
                f.write("pass\n")
            v = evaluate_node(task, node_dir)
            self.assertEqual(v["raw_score"], 3.0)
            self.assertEqual(v["canonical"], -6.0)   # -(3.0 * 2.0): "min" negates for internal max-is-better

    def test_non_finite_raw_score_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            evaluator = os.path.join(tmp, "evaluate.py")
            with open(evaluator, "w") as f:
                f.write(
                    "import json\n"
                    "print(json.dumps({'score': float('nan'), 'valid': True, 'fail_class': 'ok'}))\n"
                )
            task = make_task(tmp, f"python3 {evaluator} {{node_dir}}")
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            with open(os.path.join(node_dir, "solution.py"), "w") as f:
                f.write("pass\n")
            v = evaluate_node(task, node_dir)
            self.assertIsNone(v["raw_score"])
            self.assertEqual(v["fail_class"], "invalid")

    def test_nonzero_exit_without_verdict_is_runtime_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            evaluator = os.path.join(tmp, "evaluate.py")
            with open(evaluator, "w") as f:
                f.write("import sys\nsys.stderr.write('kaboom')\nsys.exit(1)\n")
            task = make_task(tmp, f"python3 {evaluator} {{node_dir}}")
            node_dir = os.path.join(tmp, "node")
            os.makedirs(node_dir, exist_ok=True)
            with open(os.path.join(node_dir, "solution.py"), "w") as f:
                f.write("pass\n")
            v = evaluate_node(task, node_dir)
            self.assertIsNone(v["raw_score"])
            self.assertEqual(v["fail_class"], "runtime")
            self.assertIn("kaboom", v["error"])


class TestArtifactHash(unittest.TestCase):
    def test_hash_of_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "f.txt")
            with open(p, "w") as f:
                f.write("hello")
            h = artifact_hash(p)
            self.assertTrue(h.startswith("sha256:"))

    def test_hash_of_missing_file_is_none(self):
        self.assertIsNone(artifact_hash("/no/such/file/at/all.txt"))


if __name__ == "__main__":
    unittest.main()
