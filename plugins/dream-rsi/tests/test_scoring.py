"""Unit tests for dream_rsi.scoring (SPEC S7: Equation 1, beta sweep, pareto reward)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from dream_rsi.scoring import (
    ReplayWeights, replay_score, mean_or_none, attainment_norm, curve_auc,
    effective_sequential_rounds, pareto_reward,
)


class TestReplayWeights(unittest.TestCase):
    def test_defaults(self):
        w = ReplayWeights()
        self.assertEqual(w.beta1, 0.01)
        self.assertEqual(w.beta2, 0.005)

    def test_negative_beta1_rejected(self):
        with self.assertRaises(ValueError):
            ReplayWeights(beta1=-0.1, beta2=0.0)

    def test_negative_beta2_rejected(self):
        with self.assertRaises(ValueError):
            ReplayWeights(beta1=0.0, beta2=-0.1)

    def test_zero_betas_allowed(self):
        w = ReplayWeights(beta1=0.0, beta2=0.0)
        self.assertEqual((w.beta1, w.beta2), (0.0, 0.0))


class TestReplayScore(unittest.TestCase):
    """V_i^m = max s_v - beta1*N + beta2*N/max(1,k)  (Eq. 1)."""

    def test_exact_value(self):
        w = ReplayWeights(beta1=0.01, beta2=0.005)
        v = replay_score(attainment=10.0, revealed=5, rounds=2, w=w)
        self.assertAlmostEqual(v, 10.0 - 0.01 * 5 + 0.005 * (5 / 2))

    def test_rounds_zero_uses_max_one_k(self):
        w = ReplayWeights(beta1=0.01, beta2=0.005)
        v0 = replay_score(attainment=10.0, revealed=5, rounds=0, w=w)
        v1 = replay_score(attainment=10.0, revealed=5, rounds=1, w=w)
        self.assertAlmostEqual(v0, v1)   # max(1, 0) == max(1, 1) == 1
        self.assertAlmostEqual(v0, 10.0 - 0.01 * 5 + 0.005 * 5)

    def test_none_attainment_returns_none(self):
        w = ReplayWeights()
        self.assertIsNone(replay_score(None, revealed=3, rounds=2, w=w))

    def test_non_finite_attainment_raises(self):
        w = ReplayWeights()
        with self.assertRaises(ValueError):
            replay_score(float("nan"), revealed=1, rounds=1, w=w)
        with self.assertRaises(ValueError):
            replay_score(float("inf"), revealed=1, rounds=1, w=w)

    def test_negative_revealed_or_rounds_are_floored(self):
        w = ReplayWeights(beta1=0.01, beta2=0.005)
        v = replay_score(attainment=1.0, revealed=-5, rounds=-3, w=w)
        # revealed floored to 0, rounds floored (via max(1,...)) to 1
        self.assertAlmostEqual(v, 1.0)

    def test_zero_beta_weights_return_bare_attainment(self):
        w = ReplayWeights(beta1=0.0, beta2=0.0)
        self.assertEqual(replay_score(4.2, revealed=10, rounds=3, w=w), 4.2)


class TestMeanOrNone(unittest.TestCase):
    def test_mean_of_values(self):
        self.assertAlmostEqual(mean_or_none([1.0, 2.0, 3.0]), 2.0)

    def test_any_none_makes_the_whole_mean_none(self):
        self.assertIsNone(mean_or_none([1.0, None, 3.0]))

    def test_empty_is_none(self):
        self.assertIsNone(mean_or_none([]))


class TestAttainmentNorm(unittest.TestCase):
    def test_best_none_is_zero(self):
        self.assertEqual(attainment_norm(None, baseline=0.0, world_best=10.0), 0.0)

    def test_normal_case_clipped_to_unit_interval(self):
        self.assertAlmostEqual(attainment_norm(best=5.0, baseline=0.0, world_best=10.0), 0.5)
        self.assertEqual(attainment_norm(best=20.0, baseline=0.0, world_best=10.0), 1.0)  # clipped
        self.assertEqual(attainment_norm(best=-5.0, baseline=0.0, world_best=10.0), 0.0)  # clipped

    def test_baseline_defaults_to_zero_when_none(self):
        self.assertAlmostEqual(attainment_norm(best=5.0, baseline=None, world_best=10.0), 0.5)

    def test_world_best_equal_to_baseline_is_one_if_best_meets_it(self):
        self.assertEqual(attainment_norm(best=3.0, baseline=3.0, world_best=3.0), 1.0)
        self.assertEqual(attainment_norm(best=2.9, baseline=3.0, world_best=3.0), 0.0)

    def test_world_best_none_falls_back_to_baseline_comparison(self):
        self.assertEqual(attainment_norm(best=1.0, baseline=0.0, world_best=None), 1.0)
        self.assertEqual(attainment_norm(best=-1.0, baseline=0.0, world_best=None), 0.0)


class TestCurveAuc(unittest.TestCase):
    def test_empty_curve_is_zero(self):
        self.assertEqual(curve_auc([], world_size=10, baseline=0.0, world_best=1.0), 0.0)

    def test_zero_world_size_is_zero(self):
        self.assertEqual(curve_auc([{"probes": 1, "best": 1.0}], world_size=0, baseline=0.0, world_best=1.0), 0.0)

    def test_result_is_within_unit_interval(self):
        curve = [{"probes": 1, "best": 0.2}, {"probes": 2, "best": 0.5}, {"probes": 4, "best": 1.0}]
        auc = curve_auc(curve, world_size=4, baseline=0.0, world_best=1.0)
        self.assertGreaterEqual(auc, 0.0)
        self.assertLessEqual(auc, 1.0)

    def test_monotone_nondecreasing_best_gives_higher_auc_than_flat(self):
        rising = [{"probes": 1, "best": 0.1}, {"probes": 2, "best": 0.5}, {"probes": 3, "best": 1.0}]
        flat = [{"probes": 1, "best": 0.1}, {"probes": 2, "best": 0.1}, {"probes": 3, "best": 0.1}]
        auc_rising = curve_auc(rising, world_size=3, baseline=0.0, world_best=1.0)
        auc_flat = curve_auc(flat, world_size=3, baseline=0.0, world_best=1.0)
        self.assertGreater(auc_rising, auc_flat)

    def test_step_function_holds_value_from_its_point_to_the_end(self):
        # attainment is 0 until the probe lands at x=1/4, then jumps to 1.0 and holds for the
        # remaining 3/4 of the budget axis: area == 0 (before) + 1.0 * 0.75 (held) == 0.75.
        curve = [{"probes": 1, "best": 1.0}]
        auc = curve_auc(curve, world_size=4, baseline=0.0, world_best=1.0)
        self.assertAlmostEqual(auc, 0.75)

    def test_finding_the_best_only_at_the_very_last_probe_scores_zero(self):
        # nothing is held after the final point, so revealing the best exactly at world_size
        # contributes no area at all.
        curve = [{"probes": 4, "best": 1.0}]
        auc = curve_auc(curve, world_size=4, baseline=0.0, world_best=1.0)
        self.assertAlmostEqual(auc, 0.0)

    def test_probes_beyond_world_size_are_clamped_not_negative_or_out_of_range(self):
        curve = [{"probes": 2, "best": 0.5}, {"probes": 1000, "best": 0.9}]
        auc = curve_auc(curve, world_size=4, baseline=0.0, world_best=1.0)
        self.assertGreaterEqual(auc, 0.0)
        self.assertLessEqual(auc, 1.0)
        self.assertAlmostEqual(auc, 0.25)

    def test_curve_is_sorted_by_probes_before_integration(self):
        # points given out of order should integrate identically to the sorted version
        ordered = [{"probes": 1, "best": 0.25}, {"probes": 3, "best": 1.0}]
        shuffled = [{"probes": 3, "best": 1.0}, {"probes": 1, "best": 0.25}]
        a1 = curve_auc(ordered, world_size=3, baseline=0.0, world_best=1.0)
        a2 = curve_auc(shuffled, world_size=3, baseline=0.0, world_best=1.0)
        self.assertAlmostEqual(a1, a2)


class TestEffectiveSequentialRounds(unittest.TestCase):
    def test_ceil_of_len_over_workers(self):
        batches = [["a", "b", "c"], ["d"], ["e", "f"]]
        # ceil(3/2) + ceil(1/2) + ceil(2/2) = 2 + 1 + 1 = 4
        self.assertEqual(effective_sequential_rounds(batches, workers=2), 4)

    def test_empty_batches_are_ignored(self):
        batches = [[], ["a"], []]
        self.assertEqual(effective_sequential_rounds(batches, workers=4), 1)

    def test_no_batches_is_zero(self):
        self.assertEqual(effective_sequential_rounds([], workers=4), 0)

    def test_workers_floored_to_one(self):
        batches = [["a", "b"]]
        self.assertEqual(effective_sequential_rounds(batches, workers=0), 2)   # W treated as 1


class TestParetoReward(unittest.TestCase):
    def test_reward_formula(self):
        self.assertAlmostEqual(pareto_reward(auc_mean=0.8, parallel_penalty_mean=0.4, lam=0.5), 0.8 - 0.5 * 0.4)

    def test_zero_lambda_ignores_penalty(self):
        self.assertAlmostEqual(pareto_reward(0.5, 100.0, lam=0.0), 0.5)


if __name__ == "__main__":
    unittest.main()
