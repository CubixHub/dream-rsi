"""Policy-side API (SPEC S6) — the names the paper's B.2 prompt imports from ``see.policy.api``.

This module is imported *inside the sandboxed policy process*. It must stay free of I/O.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


class LLMDesignedMethod:
    """Base class for the model-written exploration policy (B.2: ``OptimalPolicy(LLMDesignedMethod)``)."""

    def __init__(self, config: dict | None = None):
        self.config = dict(config or {})

    # Subclasses implement:
    #   plan_grid(self, context: GridPlanningContext) -> GridPlan
    #   solve(self, question, budget=None) -> SimResult


@dataclass(frozen=True)
class GridPlan:
    """How wide/deep the next *online* grid may be. Hard bound, not a target."""

    branch_count: int
    refine_count: int
    reason: str = ""


@dataclass(frozen=True)
class GridPlanningContext:
    """Prefix-safe facts for ``plan_grid`` (B.2 "Required next-cycle grid planning")."""

    hard_max_branch_count: int
    hard_max_refine_count: int
    max_workers: int
    fallback_branch_count: int
    fallback_refine_count: int
    history: tuple = ()          # tuple[dict]: earlier live_cycle_manifest.json contents (S8)
    trace_branch_count: int | None = None   # replay structural support (None online)
    trace_refine_count: int | None = None


@dataclass
class CurvePoint:
    probes: int
    rounds: int
    best: float | None


@dataclass
class SimResult:
    """What a policy's ``solve`` returns: the trajectory summary the harness scores."""

    curve: list = field(default_factory=list)      # list[CurvePoint]
    batches: list = field(default_factory=list)    # list[list[str]]
    probes: int = 0
    rounds: int = 0
    best: float | None = None
    stop_reason: str = ""
    notes: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def _budget_done(question, budget) -> bool:
    """B.2 loop guard: stop when the probe budget (if any) or the round limit is exhausted."""
    if budget is not None and question.budget_spent >= int(budget):
        return True
    return question.rounds_used >= question.round_limit


def _record_curve(res: SimResult, question) -> None:
    res.curve.append(CurvePoint(question.budget_spent, question.rounds_used, question.best_so_far))


def finalize_result(question, res: SimResult) -> SimResult:
    res.probes = question.budget_spent
    res.rounds = question.rounds_used
    res.best = question.best_so_far
    res.batches = [list(b) for b in question.batches()]
    if not res.stop_reason:
        res.stop_reason = question.stop_reason or "empty_batch"
    return res


def legal_grid_plan(plan: Any, ctx: GridPlanningContext) -> tuple[bool, str]:
    if not isinstance(plan, GridPlan):
        return False, f"plan_grid must return GridPlan, got {type(plan).__name__}"
    if not (1 <= int(plan.branch_count) <= ctx.hard_max_branch_count):
        return False, f"branch_count {plan.branch_count} outside [1, {ctx.hard_max_branch_count}]"
    if not (0 <= int(plan.refine_count) <= ctx.hard_max_refine_count):
        return False, f"refine_count {plan.refine_count} outside [0, {ctx.hard_max_refine_count}]"
    return True, ""
