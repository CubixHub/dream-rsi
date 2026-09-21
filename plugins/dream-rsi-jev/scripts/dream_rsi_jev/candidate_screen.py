"""Feature 5: semantic pre-screen of a developer's candidate policy module (B.2 hard constraints)."""
from __future__ import annotations

from .client import get_client, noul, clip_text, JevError
from .config import jev_config, feature, enabled

CHECKS = {
    "absolute_thresholds": "Does the policy compare scores against hard-coded absolute score cutoffs or targets (e.g. `score > 0.9`) instead of thresholds relative to the revealed prefix?",
    "decides_on_bookkeeping": "Does the policy use `best_so_far` or `budget_spent` to decide what to explore (rather than deriving statistics from `observed()`)?",
    "singleton_when_many": "Can the policy return a batch of one cell while several other eligible frontiers or roots would also qualify (serial probing)?",
    "nondeterministic": "Could the policy make different decisions on identical inputs (randomness, iteration over unordered sets, wall-clock)?",
    "no_plan_grid": "Is the `plan_grid` method missing, or can it return something other than a GridPlan on some path?",
    "permanent_starvation": "Can a single repairable failure permanently exclude a branch that had a good earlier score?",
}


def screen_candidate(task, t: int, m: int, source: str) -> dict | None:
    if not enabled(task, "candidate_screen"):
        return None
    f = feature(task, "candidate_screen")
    client = get_client(task, jev_config(task))
    try:
        ans = client.ask({"policy_source": clip_text(source, 16000)}, {k: noul(v) for k, v in CHECKS.items()}, feature="candidate_screen")
    except JevError as e:
        return {"reject": False, "notes": [f"jev candidate screen unavailable: {e}"]}
    thr = float(f.get("reject_threshold", 0.85))
    flagged = {k: ans[k]["noul"] for k in CHECKS if ans[k]["noul"] >= 0.5}
    notes = [f"jev candidate screen ({client.model}{', MOCK' if client.is_mock else ''}): " +
             (", ".join(f"{k}={p:.2f}" for k, p in sorted(flagged.items(), key=lambda kv: -kv[1])) if flagged else "no concerns ≥ 0.5")]
    reject = f.get("mode", "warn") == "reject" and any(p >= thr for p in flagged.values())
    if reject:
        notes.append(f"rejected: a check exceeded {thr}")
    return {"reject": reject, "notes": notes, "checks": {k: ans[k]["noul"] for k in CHECKS}}
