"""Unit tests for dream_rsi.dream (SPEC S7/S9: offline evaluation, revision cycle, selection)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from _util import init_toy_task, make_temp_dir, rmtree

from dream_rsi import dream as D
from dream_rsi.rollout import rstate_path, tree_path, manifest_path, baseline_score
from dream_rsi.tree import DiscoveryTree, Grid, Node, atomic_write_json, read_json, cell_id
from dream_rsi.state import now_iso

TINY_BETA_SWEEP = [0.5]   # keep subprocess replay fan-out small: 1 world x (1 default + 1 sweep)

BETTER_CANDIDATE_SRC = """
NAME = "OptimalPolicy"
from dream_rsi.policy_api import LLMDesignedMethod, SimResult, _record_curve, finalize_result, GridPlan


class OptimalPolicy(LLMDesignedMethod):
    def __init__(self, config=None):
        super().__init__(config)
        self.beta = float(self.config.get("beta", 0.5))

    def plan_grid(self, context):
        return GridPlan(context.fallback_branch_count, context.fallback_refine_count, "fixed")

    def solve(self, question, budget=None):
        # deliberately probes only the (known-best) winning root once, then stops: fewer
        # revealed nodes than a policy that also explores/refines the losing branch.
        question.reset()
        res = SimResult()
        roots = question.legal_roots()
        if roots:
            question.probe_batch([roots[0]], on_reveal=lambda o: _record_curve(res, question))
        return finalize_result(question, res)
"""

DISQUALIFIED_CANDIDATE_SRC = """
import os
NAME = "OptimalPolicy"
class OptimalPolicy:
    def __init__(self, config=None):
        pass
    def plan_grid(self, context):
        return None
    def solve(self, question, budget=None):
        return None
"""


def make_frozen_world(task, t, nodes, branch_count, refine_count):
    """Build a synthetic frozen world (tree.json + rollout_state.json + manifest) on disk."""
    it_dir = task.iteration_dir(t)
    os.makedirs(it_dir, exist_ok=True)
    tree = DiscoveryTree(t, Grid(branch_count, refine_count), nodes,
                         meta={"policy_version": "baseline", "created_at": now_iso()})
    tree.save(tree_path(it_dir))
    rs = {"status": "frozen", "iteration": t, "executed_batches": [[n.id] for n in nodes],
          "rounds": len(nodes), "agent_calls": len(nodes), "started_at": now_iso(),
          "finished_at": now_iso(), "stop_reason": "test_fixture", "plan_status": "fallback",
          "policy_sha": "test"}
    atomic_write_json(rstate_path(it_dir), rs)
    manifest = {"iteration": t, "policy_version": "baseline", "policy_sha": "test", "beta": 0.6,
               "planned_grid": {"branch_count": branch_count, "refine_count": refine_count},
               "effective_grid": {"branch_count": branch_count, "refine_count": refine_count},
               "opened_branches": branch_count, "max_depth": refine_count, "probes": len(nodes),
               "rounds": len(nodes), "best_score": tree.best(), "baseline_score": baseline_score(task),
               "agent_calls": len(nodes), "wall_sec": 1.0, "stop_reason": "test_fixture",
               "finished_at": now_iso()}
    atomic_write_json(manifest_path(it_dir), manifest)
    return it_dir


def node(branch, attempt, seq, score, parent_id=None, fail_class="ok"):
    return Node(id=cell_id(branch, attempt), branch=branch, attempt=attempt, parent_id=parent_id,
                seq=seq, round=seq + 1, created_at=now_iso(), score=score, raw_score=score,
                valid=(fail_class == "ok"), evaluated=True, fail_class=fail_class)


class DreamTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp_dir()
        self.root = os.path.join(self.tmp, ".dream-rsi")
        # small workers/replay_rounds; candidates_per_revision=1 (single output file per version)
        self.task = init_toy_task(self.root, workers=2, rounds=2, replay_rounds=3, revisions=3,
                                  beta_sweep=TINY_BETA_SWEEP)

    def tearDown(self):
        rmtree(self.tmp)


class TestTieBreakRetainsIncumbent(DreamTestBase):
    def test_tie_keeps_v0(self):
        base = baseline_score(self.task)
        # branch 0: root (below baseline+delta) then a refinement that is the world's best.
        nodes = [node(0, 0, seq=0, score=base + 0.5), node(0, 1, seq=1, score=base + 0.8, parent_id="b00a00")]
        make_frozen_world(self.task, 1, nodes, branch_count=2, refine_count=1)

        ds = D.start_dream(self.task, 1)
        self.assertIsNotNone(ds["versions"][0]["V"])

        # v1 candidate: byte-identical to the incumbent baseline policy -> identical trajectory -> exact tie.
        D.prepare_revision(self.task, 1, 1)
        with open(self.task.policy_file(), "r", encoding="utf-8") as f:
            incumbent_src = f.read()
        vdir = D.version_dir(self.task, 1, 1)
        with open(os.path.join(vdir, "policy.py"), "w", encoding="utf-8") as f:
            f.write(incumbent_src)
        D.accept_revision(self.task, 1, 1)

        sel = D.select(self.task, 1)
        self.assertEqual(sel["winner"], "v0")
        self.assertIn("retained the incumbent", sel["note"])


class TestBetterCandidateWinsAndDisqualifiedIsRejected(DreamTestBase):
    def test_full_cycle(self):
        base = baseline_score(self.task)
        # branch 0 holds the world's best at attempt 0; a refinement regresses. A policy that
        # opens both roots and then refines (like the baseline) will reveal 2+ nodes; a policy
        # that recognizes branch 0's root as sufficient and stops needs only 1.
        nodes = [
            node(0, 0, seq=0, score=base + 1.0),
            node(0, 1, seq=1, score=base + 0.2, parent_id="b00a00"),   # regression
        ]
        make_frozen_world(self.task, 1, nodes, branch_count=3, refine_count=2)

        ds = D.start_dream(self.task, 1)
        v0 = ds["versions"][0]
        self.assertIsNone(v0["disqualified"])
        self.assertIsNotNone(v0["V"])

        # v1: disqualified candidate (fails the AST gate).
        D.prepare_revision(self.task, 1, 1)
        vdir1 = D.version_dir(self.task, 1, 1)
        with open(os.path.join(vdir1, "policy.py"), "w", encoding="utf-8") as f:
            f.write(DISQUALIFIED_CANDIDATE_SRC)
        D.accept_revision(self.task, 1, 1)

        ds_after_v1 = read_json(D.dream_state_path(self.task, 1))
        self.assertEqual(ds_after_v1["versions"][1]["m"], 1)
        self.assertIsNotNone(ds_after_v1["versions"][1]["disqualified"])
        self.assertEqual(len(ds_after_v1["rejected"]), 1)
        self.assertEqual(ds_after_v1["rejected"][0]["version"], "v1")

        # v2: a strictly better candidate (same best, fewer revealed probes -> higher Eq. 1 score).
        D.prepare_revision(self.task, 1, 2)
        vdir2 = D.version_dir(self.task, 1, 2)
        with open(os.path.join(vdir2, "policy.py"), "w", encoding="utf-8") as f:
            f.write(BETTER_CANDIDATE_SRC)
        res2 = D.accept_revision(self.task, 1, 2)
        self.assertIsNone(res2["disqualified"])
        self.assertGreater(res2["V"], v0["V"])

        sel = D.select(self.task, 1)
        self.assertEqual(sel["winner"], "v2")
        self.assertIn("selected v2 in place of the incumbent", sel["note"])

        # required per-version artifacts exist.
        v0dir = D.version_dir(self.task, 1, 0)
        for fname in ("feedback.md", "beta_sweep.json", "policy_execution_traces.jsonl", "policy.py"):
            self.assertTrue(os.path.isfile(os.path.join(v0dir, fname)), fname)
        self.assertTrue(os.path.isfile(os.path.join(D.version_dir(self.task, 1, 2), "PROMPT.md")))

        # the selected policy is deployed and archived to history.
        with open(self.task.policy_file(), "r", encoding="utf-8") as f:
            deployed = f.read()
        with open(os.path.join(vdir2, "policy.py"), "r", encoding="utf-8") as f:
            winner_src = f.read()
        self.assertEqual(deployed, winner_src)
        hist_dir = os.path.join(self.task.policies_dir(), "history")
        self.assertTrue(os.path.isfile(os.path.join(hist_dir, "iter_0001_v2.py")))
        self.assertTrue(os.path.isfile(os.path.join(hist_dir, "iter_0001_v1.py")))   # disqualified, still archived
        self.assertTrue(os.path.isfile(os.path.join(hist_dir, "iter_0001_v0.py")))


if __name__ == "__main__":
    unittest.main()
