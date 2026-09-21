"""Replay one policy over one frozen world; score it (SPEC S5/S7)."""
from __future__ import annotations

from .policy_runner import run_policy
from .scoring import ReplayWeights, replay_score, curve_auc, effective_sequential_rounds
from .tree import DiscoveryTree


def pressure_signals(trail, stop_reason, workers: int, legal_at_stop=None) -> dict:
    """Choice-pressure diagnostics from an already-recorded trail (self-discovered: iter2 b00a00, iter3 b00a00).

    ``branch``: a round had more legal candidates than worker slots (the original signal);
    ``width``:  a round opened fewer cells than it legally could have;
    ``stop``:   the policy submitted an empty batch while legal actions remained.
    Any of the three means the policy exercised a real judgment the replay can discriminate on.
    """
    trail = list(trail or [])
    branch_rounds = sum(1 for t in trail if int(t.get("legal_before", 0)) > int(t.get("workers", workers)))
    width_rounds = sum(1 for t in trail
                       if len(t.get("batch") or []) < min(int(t.get("legal_before", 0)), int(t.get("workers", workers))))
    if legal_at_stop is None:      # replays recorded before 1.3.0 lack the exact count: best available proxy
        legal_at_stop = int(trail[-1].get("legal_before", 0)) if trail else 0
    stop = bool(trail) and stop_reason == "empty_batch" and int(legal_at_stop) > 0
    return {"pressure_rounds": branch_rounds, "had_selection_pressure": branch_rounds > 0,
            "width_pressure_rounds": width_rounds, "had_width_pressure": width_rounds > 0,
            "had_stop_pressure": stop,
            "had_choice_pressure": branch_rounds > 0 or width_rounds > 0 or stop}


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
    sig = pressure_signals(trail, r.get("stop_reason"), workers, r.get("legal_at_stop"))
    return {
        "status": "ok", "V": V, "best": best, "revealed_n": n, "rounds": k, "revealed": r["revealed"],
        **sig, "legal_at_stop": r.get("legal_at_stop"),
        "batches": batches, "trail": r.get("trail", []), "curve": r.get("curve", []),
        "stop_reason": r.get("stop_reason"), "world_size": world_size, "world_best": world_best,
        "auc": curve_auc(r.get("curve", []), world_size, baseline_score, world_best),
        "eff_seq_rounds": effective_sequential_rounds(batches, workers),
        "stderr": out.get("stderr", ""),
    }
