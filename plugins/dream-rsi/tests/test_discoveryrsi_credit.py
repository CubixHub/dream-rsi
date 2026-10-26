"""Hypothesis credit optimization (paper Section 3.3, Appendix B) -- hand-computed small cases."""
import json
import os
import shutil
import tempfile
import unittest

from discovery_rsi import credit as C
from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore, HypothesisNode, Contribution, Assessment


def _make_task():
    root = tempfile.mkdtemp(prefix="discoveryrsi-credit-")
    run_dir = os.path.join(root, ".discovery-rsi")
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "question.md"), "w") as f:
        f.write("q\n")
    with open(os.path.join(run_dir, "task.json"), "w") as f:
        json.dump({"name": "t", "agent": {"worker": "mock"}}, f)
    return Task.load(run_dir), root


def _node(nid, parents=(), op="generate", claim=None, plan="p"):
    return HypothesisNode(id=nid, claim=claim or f"claim-{nid}", investigation_plan=plan,
                          decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                          parents=list(parents), operation=op)


class TestPairwiseUpdate(unittest.TestCase):
    def test_decisive_a_wins_moves_means_apart_and_shrinks_variance(self):
        a = C.Rating(0.0, 8.3333)
        b = C.Rating(0.0, 8.3333)
        a2, b2 = C.pairwise_update(a, b, "a", beta=8.3333, epsilon=0.5)
        self.assertGreater(a2.mu, a.mu)
        self.assertLess(b2.mu, b.mu)
        self.assertLess(a2.sigma, a.sigma)
        self.assertLess(b2.sigma, b.sigma)

    def test_tie_keeps_means_equal_but_shrinks_variance(self):
        a = C.Rating(0.0, 8.3333)
        b = C.Rating(0.0, 8.3333)
        a2, b2 = C.pairwise_update(a, b, "tie", beta=8.3333, epsilon=0.5)
        self.assertAlmostEqual(a2.mu, b2.mu, places=6)
        self.assertLess(a2.sigma, a.sigma)

    def test_insufficient_evidence_is_a_noop(self):
        a = C.Rating(1.0, 5.0)
        b = C.Rating(-1.0, 5.0)
        a2, b2 = C.pairwise_update(a, b, "insufficient_evidence", beta=8.3333, epsilon=0.5)
        self.assertEqual((a2.mu, a2.sigma), (a.mu, a.sigma))
        self.assertEqual((b2.mu, b2.sigma), (b.mu, b.sigma))


class TestLedger(unittest.TestCase):
    def setUp(self):
        self.task, self.root = _make_task()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.store = RecordStore(self.task)
        self.cfg = dict(self.task["credit"])

    def test_no_credit_for_ancestry_or_participation_alone(self):
        # h1 generated with a real contribution; h2 "evolves" h1 (ancestry link) but we deliberately
        # record NO contribution for h2's own history and NO contribution crediting h1 further.
        self.store.add_node(_node("h1"))
        self.store.add_contribution(Contribution(id="c1", node_id="h1", history_id="hist-gen",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_node(_node("h2", parents=["h1"], op="evolve"))
        # no Contribution for h2 at all: ancestry alone must not create a credit edge
        self.store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="hist-crit",
                                             subject_a="h1", subject_b="h2", outcome="a"))
        ledger = C.compute_ledger(self.store, self.cfg)
        self.assertEqual(ledger.final.get("h2", {}), {})
        self.assertNotIn("h1", ledger.final.get("h2", {}))

    def test_duplicate_proposals_suppressed(self):
        self.store.add_node(_node("h1", claim="same claim", plan="same plan"))
        self.store.add_node(_node("h2", claim="same claim", plan="same plan"))
        self.store.add_contribution(Contribution(id="c1", node_id="h1", history_id="hist1",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_contribution(Contribution(id="c2", node_id="h2", history_id="hist2",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_node(_node("h3", claim="other claim"))
        self.store.add_contribution(Contribution(id="c3", node_id="h3", history_id="hist3",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="crit1",
                                             subject_a="h1", subject_b="h3", outcome="a"))
        self.store.add_assessment(Assessment(id="a2", kind="pairwise_critique", history_id="crit2",
                                             subject_a="h2", subject_b="h3", outcome="a"))
        ledger = C.compute_ledger(self.store, self.cfg)
        self.assertIn("h2", ledger.duplicates_suppressed)
        self.assertEqual(ledger.hypothesis_weights["h2"], 0.0)
        self.assertEqual(sum(ledger.final.get("h2", {}).values()), 0.0)

    def test_trajectory_weight_is_capped_at_w_max(self):
        cfg = dict(self.cfg)
        cfg["w_max"] = 1.0
        cfg["gamma_coordination"] = 0.0   # all credit to production pool, simplifies the hand check
        cfg["c_local"] = 100.0
        cfg["c_global"] = 100.0
        # One history produces many distinct, well-rated hypotheses: total credit must still cap at w_max.
        for i in range(6):
            nid = f"h{i}"
            self.store.add_node(_node(nid, claim=f"distinct claim {i}"))
            self.store.add_contribution(Contribution(id=f"c{i}", node_id=nid, history_id="prolific-history",
                                                      role="generation", contribution_type="proposal"))
        ids = [f"h{i}" for i in range(6)]
        for i in range(len(ids) - 1):
            self.store.add_assessment(Assessment(id=f"a{i}", kind="pairwise_critique", history_id=f"crit{i}",
                                                 subject_a=ids[i], subject_b=ids[i + 1], outcome="a"))
        ledger = C.compute_ledger(self.store, cfg)
        self.assertLessEqual(ledger.trajectory_weights.get("prolific-history", 0.0), 1.0 + 1e-9)

    def test_contributor_shares_split_lead_and_production(self):
        self.store.add_node(_node("h1"))
        self.store.add_contribution(Contribution(id="c1", node_id="h1", history_id="gen-hist",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_contribution(Contribution(id="c2", node_id="h1", history_id="lead-hist",
                                                  role="lead", contribution_type="coordination_decision"))
        self.store.add_node(_node("h2"))
        self.store.add_contribution(Contribution(id="c3", node_id="h2", history_id="gen-hist-2",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="crit1",
                                             subject_a="h1", subject_b="h2", outcome="a"))
        ledger = C.compute_ledger(self.store, self.cfg)
        gamma = self.cfg["gamma_coordination"]
        alloc = ledger.allocations["h1"]
        self.assertAlmostEqual(alloc["lead-hist"] / alloc["gen-hist"], gamma / (1 - gamma), places=6)

    def test_missing_pool_share_is_unallocated_not_redistributed(self):
        # h1 has a production contribution only (no Lead coordination record for it): the
        # coordination fraction gamma must remain unallocated, not flow to the producer.
        self.store.add_node(_node("h1"))
        self.store.add_contribution(Contribution(id="c1", node_id="h1", history_id="gen-hist",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_node(_node("h2"))
        self.store.add_contribution(Contribution(id="c2", node_id="h2", history_id="gen-hist-2",
                                                  role="generation", contribution_type="proposal"))
        self.store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="crit1",
                                             subject_a="h1", subject_b="h2", outcome="a"))
        ledger = C.compute_ledger(self.store, self.cfg)
        gamma = self.cfg["gamma_coordination"]
        total_share = sum(ledger.allocations["h1"].values())
        # total_share should reflect only the (1-gamma) production share of the (capped) hypothesis weight
        self.assertLessEqual(total_share, ledger.local_caps["h1"] * (1 - gamma) + 1e-9)


if __name__ == "__main__":
    unittest.main()
