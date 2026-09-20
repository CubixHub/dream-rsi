"""Equation 1, the beta sweep and the B.2 pareto reward (SPEC S7). Pure arithmetic, no I/O."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ReplayWeights:
    beta1: float = 0.01     # PAPER-GAP: values unspecified; defaults assume scores O(1)
    beta2: float = 0.005

    def __post_init__(self):
        if self.beta1 < 0 or self.beta2 < 0:
            raise ValueError("beta1, beta2 must be >= 0 (§3: fixed coefficients β1, β2 ≥ 0)")


def replay_score(attainment: float | None, revealed: int, rounds: int, w: ReplayWeights) -> float | None:
    """V_i^m = max s_v − β1·N + β2·N / max(1, k). ``None`` when nothing scored was revealed."""
    if attainment is None:
        return None
    if not math.isfinite(attainment):
        raise ValueError("attainment must be finite")
    n = max(0, int(revealed))
    k = max(1, int(rounds))
    return float(attainment) - w.beta1 * n + w.beta2 * (n / k)


def mean_or_none(values):
    vals = [v for v in values]
    if any(v is None for v in vals) or not vals:
        return None
    return sum(vals) / len(vals)


def attainment_norm(best: float | None, baseline: float | None, world_best: float | None) -> float:
    """Normalized attainment in [0,1] for the sweep curve (S7)."""
    if best is None:
        return 0.0
    if baseline is None:
        baseline = 0.0
    if world_best is None or world_best <= baseline:
        return 1.0 if best >= (world_best if world_best is not None else baseline) else 0.0
    return min(1.0, max(0.0, (best - baseline) / (world_best - baseline)))


def curve_auc(curve: list[dict], world_size: int, baseline, world_best) -> float:
    """Area under best-attainment-so-far vs cumulative probes/world_size (step curve, in [0,1])."""
    if world_size <= 0:
        return 0.0
    pts = sorted(((int(p["probes"]), p.get("best")) for p in curve), key=lambda t: t[0])
    if not pts:
        return 0.0
    area = 0.0
    prev_x = 0.0
    cur = 0.0
    for probes, best in pts:
        x = min(1.0, probes / world_size)
        area += cur * (x - prev_x)
        cur = max(cur, attainment_norm(best, baseline, world_best))
        prev_x = x
    area += cur * (1.0 - prev_x)   # hold the final attainment to the end of the budget axis
    return area


def effective_sequential_rounds(batches: list[list[str]], workers: int) -> int:
    W = max(1, int(workers))
    return sum(math.ceil(len(b) / W) for b in batches if b)


def pareto_reward(auc_mean: float, parallel_penalty_mean: float, lam: float) -> float:
    return auc_mean - lam * parallel_penalty_mean
