"""Replay one policy over one frozen world; score it (SPEC S5/S7)."""
from __future__ import annotations

from .policy_runner import run_policy
from .scoring import ReplayWeights, replay_score, curve_auc, effective_sequential_rounds
from .tree import DiscoveryTree


def replay_world(policy_source: str, tree: DiscoveryTree, workers: int, round_limit: int,
                 baseline_score, config: dict | None, weights: ReplayWeights,
                 limits: dict | None = None, directions=None) -> dict:
    """Returns a dict with status, V (or None), and the trajectory details."""
    req = {
        "mode": "replay", "policy_source": policy_source, "tree": tree.to_dict(),
        "workers": int(workers), "round_limit": int(round_limit), "baseline_score": baseline_score,
        "config": dict(config or {}), "budget": None, "directions": list(directions or []),
    }
    out = run_policy(req, limits)
    world_size = len(tree)
    world_best = tree.best()
    if out.get("status") != "ok":
        return {"status": out.get("status", "error"), "reason": out.get("reason"), "V": None,
                "revealed": out.get("revealed", []), "trail": out.get("trail", []),
                "stderr": out.get("stderr", ""), "world_size": world_size}
    r = out["result"]
    n = len(r.get("revealed", []))
    k = int(r.get("rounds", 0))
    best = r.get("best")
    V = replay_score(best, n, k, weights)
    batches = r.get("batches", [])
    trail = r.get("trail", [])
    # selection pressure: did the policy ever have more legal candidates than it could open in one round?
    pressure_rounds = sum(1 for t in trail if int(t.get("legal_before", 0)) > int(t.get("workers", workers)))
    return {
        "status": "ok", "V": V, "best": best, "revealed_n": n, "rounds": k, "revealed": r["revealed"],
        "had_selection_pressure": pressure_rounds > 0, "pressure_rounds": pressure_rounds,
        "batches": batches, "trail": r.get("trail", []), "curve": r.get("curve", []),
        "stop_reason": r.get("stop_reason"), "world_size": world_size, "world_best": world_best,
        "auc": curve_auc(r.get("curve", []), world_size, baseline_score, world_best),
        "eff_seq_rounds": effective_sequential_rounds(batches, workers),
        "stderr": out.get("stderr", ""),
    }
