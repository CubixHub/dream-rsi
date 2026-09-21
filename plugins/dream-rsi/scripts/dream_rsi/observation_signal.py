"""The four helper signals B.2 names (``see.policy.observation_signal``).

They read only revealed observations handed to them; they never touch the world.
"""
from __future__ import annotations

HARD_FAIL_CLASSES = ("env",)            # dependency/environment failures: not repairable by the agent
REPAIRABLE_FAIL_CLASSES = ("compile", "runtime", "invalid", "timeout", "no_artifact")


def probe_improved_vs_parent(obs) -> bool:
    d = getattr(obs, "delta_vs_parent", None)
    return d is not None and d > 0


def probe_improved_vs_baseline(obs) -> bool:
    d = getattr(obs, "delta_vs_baseline", None)
    return d is not None and d > 0


def branch_failed_hard(obs) -> bool:
    """A single observation that is a hard (environment-class) failure with no score.

    Self-discovered fix (2026-09-21 self-run, iter2 b01a01): an *unevaluated* observation used to count as
    hard regardless of its ``fail_class``, contradicting ``REPAIRABLE_FAIL_CLASSES`` (``no_artifact`` is
    repairable) and treating ``duplicate``/``screened`` nodes (saturation signals, not failures) as hard, so
    two such rounds could permanently close a branch under the baseline policy's streak rule.
    """
    fc = getattr(obs, "fail_class", "ok")
    return fc in HARD_FAIL_CLASSES and getattr(obs, "score", None) is None


def branch_promising(observations, baseline=None, min_valid=1) -> bool:
    """Trajectory-level: the branch has a successful anchor and its trend is not clearly collapsing.

    ``observations`` is the ordered prefix trajectory of one branch (attempt order).
    """
    obs = [o for o in observations if getattr(o, "evaluated", False)]
    scored = [o for o in obs if getattr(o, "score", None) is not None and getattr(o, "fail_class", "ok") == "ok"]
    if len(scored) < min_valid:
        return False
    best = max(o.score for o in scored)
    if baseline is not None and best <= baseline:
        return False
    last = obs[-1]
    if last in scored and last.score >= best:
        return True
    # a recent failure or regression is still promising if it is repairable
    fc = getattr(last, "fail_class", "ok")
    return fc == "ok" or fc in REPAIRABLE_FAIL_CLASSES
