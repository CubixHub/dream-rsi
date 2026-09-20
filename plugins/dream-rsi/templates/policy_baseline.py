"""Baseline exploration policy: parallel refining (the paper's initial policy, §4).

Prefix signals: per-branch trajectory of revealed scores and failure classes.
Batch rule: round 1 opens up to W roots; later rounds refine every open, non-exhausted branch
frontier, up to W per round; stop when no frontier remains or a stagnation window (scaled by
beta) passes with no improvement of the best revealed score.
Beta schedule: beta in [0,1] fixed per episode; higher beta => more patience (longer stagnation
window) and weaker pruning (branches are only closed after more consecutive hard failures).
Default beta: 0.6 (moderately exploratory; no live history yet).
Grid planning: conservative bootstrap from the context's fallback caps when history is empty;
otherwise keep the most recent effective grid.
Safeguards: never prunes a branch on a single repairable failure; never issues a serial batch when
several frontiers are eligible; always terminates on an empty batch.
"""
from dream_rsi.policy_api import (
    LLMDesignedMethod, SimResult, _budget_done, _record_curve, finalize_result,
    GridPlan, GridPlanningContext,
)
from dream_rsi.observation_signal import branch_failed_hard

NAME = "OptimalPolicy"


class OptimalPolicy(LLMDesignedMethod):
    def __init__(self, config=None):
        super().__init__(config)
        self.beta = float(self.config.get("beta", 0.6))

    # ---- B.2: beta is fixed within an episode; every threshold routes through one schedule ----
    def _schedule(self, beta):
        beta = min(1.0, max(0.0, beta))
        return {
            "patience_rounds": 1 + int(round(3 * beta)),      # rounds without improvement before stopping
            "hard_fail_streak": 1 + int(round(2 * beta)),     # consecutive hard failures that close a branch
        }

    # ---- B.2: deterministic next-cycle grid planning ----
    def plan_grid(self, context: GridPlanningContext) -> GridPlan:
        hist = list(context.history or ())
        if not hist:
            w = max(1, min(context.fallback_branch_count, context.hard_max_branch_count))
            r = max(0, min(context.fallback_refine_count, context.hard_max_refine_count))
            return GridPlan(branch_count=w, refine_count=r,
                            reason="no history: conservative bootstrap from fallback caps")
        last = hist[-1]
        eg = last.get("effective_grid") or last.get("planned_grid") or {}
        w = int(eg.get("branch_count", context.fallback_branch_count))
        r = int(eg.get("refine_count", context.fallback_refine_count))
        w = max(1, min(w, context.hard_max_branch_count))
        r = max(0, min(r, context.hard_max_refine_count))
        return GridPlan(branch_count=w, refine_count=r,
                        reason="keep the most recent effective grid (baseline policy)")

    # ---- decision loop ----
    def solve(self, question, budget=None):
        question.reset()
        res = SimResult()
        sched = self._schedule(self.beta)
        closed = set()
        best_seen = None
        stale_rounds = 0
        while not _budget_done(question, budget):
            prefix = question.observed()
            self._update_closed(closed, prefix, sched)
            batch = self._select_batch(question, prefix, closed)
            if not batch:
                break
            before = question.best_so_far
            question.probe_batch(batch, on_reveal=lambda _o: _record_curve(res, question))
            after = question.best_so_far
            if after is not None and (best_seen is None or after > best_seen):
                best_seen = after
                stale_rounds = 0
            else:
                stale_rounds += 1
            if before is not None and stale_rounds >= sched["patience_rounds"]:
                break
        return finalize_result(question, res)

    def _branch_trajectories(self, prefix):
        by_branch = {}
        for cid, obs in prefix.items():
            by_branch.setdefault(obs.branch, []).append(obs)
        for b in by_branch:
            by_branch[b].sort(key=lambda o: o.attempt)
        return by_branch

    def _update_closed(self, closed, prefix, sched):
        for b, traj in self._branch_trajectories(prefix).items():
            streak = 0
            for o in reversed(traj):
                if branch_failed_hard(o):
                    streak += 1
                else:
                    break
            if streak >= sched["hard_fail_streak"]:
                closed.add(b)

    def _select_batch(self, question, prefix, closed):
        W = question.max_parallelism
        legal = question.legal_actions()
        if not prefix:
            roots = question.legal_roots()
            return roots[:W]
        frontiers = [c for c in legal if question.meta(c).attempt > 0 and question.meta(c).branch not in closed]
        # deterministic priority: branches with the highest latest score first
        traj = self._branch_trajectories(prefix)

        def key(c):
            m = question.meta(c)
            last = traj[m.branch][-1]
            s = last.score if last.score is not None else float("-inf")
            return (-s, m.branch)

        frontiers.sort(key=key)
        batch = frontiers[:W]
        if len(batch) < W:
            # keep workers busy: open new roots with the remaining slots
            batch += question.legal_roots()[: W - len(batch)]
        return batch
