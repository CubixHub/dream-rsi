"""Wide-then-prune portfolio.

Prefix signals: per-branch anchor (best ok score), last delta_vs_parent, failure streak. Batch rule:
round 1 opens all legal roots up to W; later rounds build a portfolio: exploitation = frontiers whose
last step improved, exploration = one unopened root if any, recovery = at most one frontier whose last
observation is a repairable failure. Prune a branch after two consecutive regressions (scaled by beta).
Beta: higher -> more regressions tolerated, longer patience. Default beta 0.5. plan_grid: widen by one
when the last cycle's best improved, else keep. Safeguards: one failure never closes a branch; stop only
when no legal candidate is worth probing.
"""
from dream_rsi.policy_api import (LLMDesignedMethod, SimResult, _budget_done, _record_curve,
                                  finalize_result, GridPlan, GridPlanningContext)
from dream_rsi.observation_signal import probe_improved_vs_parent

NAME = "OptimalPolicy"
REPAIRABLE = ("compile", "runtime", "invalid", "timeout", "no_artifact")


class OptimalPolicy(LLMDesignedMethod):
    def __init__(self, config=None):
        super().__init__(config)
        self.beta = float(self.config.get("beta", 0.5))

    def _schedule(self, beta):
        beta = min(1.0, max(0.0, beta))
        return {"max_regress": 1 + int(round(2 * beta)), "patience": 1 + int(round(2 * beta))}

    def plan_grid(self, context: GridPlanningContext) -> GridPlan:
        hist = list(context.history or ())
        if len(hist) < 1:
            return GridPlan(min(context.fallback_branch_count, context.hard_max_branch_count),
                            min(context.fallback_refine_count, context.hard_max_refine_count), "bootstrap")
        last = hist[-1]
        eg = last.get("effective_grid") or {}
        w = int(eg.get("branch_count", context.fallback_branch_count))
        r = int(eg.get("refine_count", context.fallback_refine_count))
        if len(hist) >= 2 and (last.get("best_score") or 0) > (hist[-2].get("best_score") or 0):
            w += 1
        return GridPlan(max(1, min(w, context.hard_max_branch_count)), max(0, min(r, context.hard_max_refine_count)),
                        "widen by one after an improving cycle, else keep")

    def solve(self, question, budget=None):
        question.reset()
        res = SimResult()
        s = self._schedule(self.beta)
        closed = set()
        stale, best = 0, None
        while not _budget_done(question, budget):
            prefix = question.observed()
            W = question.max_parallelism
            if not prefix:
                batch = question.legal_roots()[:W]
            else:
                by_b = {}
                for o in prefix.values():
                    by_b.setdefault(o.branch, []).append(o)
                for b, traj in by_b.items():
                    traj.sort(key=lambda o: o.attempt)
                    reg = 0
                    for o in reversed(traj):
                        d = o.delta_vs_parent
                        if d is not None and d < 0:
                            reg += 1
                        else:
                            break
                    if reg >= s["max_regress"]:
                        closed.add(b)
                fronts = [c for c in question.legal_actions() if question.meta(c).attempt > 0
                          and question.meta(c).branch not in closed]
                exploit, recover = [], []
                for c in fronts:
                    last = by_b[question.meta(c).branch][-1]
                    if last.fail_class in REPAIRABLE:
                        recover.append(c)
                    elif probe_improved_vs_parent(last) or last.attempt == 0:
                        exploit.append(c)
                def anchor(c):
                    vals = [o.score for o in by_b[question.meta(c).branch] if o.score is not None]
                    return -(max(vals) if vals else float("-inf"))
                exploit.sort(key=lambda c: (anchor(c), question.meta(c).branch))
                recover.sort(key=lambda c: (anchor(c), question.meta(c).branch))
                batch = []
                roots = question.legal_roots()
                if roots:
                    batch.append(roots[0])
                if recover:
                    batch.append(recover[0])
                for c in exploit:
                    if len(batch) >= W:
                        break
                    if c not in batch:
                        batch.append(c)
                if len(batch) < W:
                    for c in fronts:
                        if len(batch) >= W:
                            break
                        if c not in batch:
                            batch.append(c)
                batch = batch[:W]
            if not batch:
                break
            question.probe_batch(batch, on_reveal=lambda _o: _record_curve(res, question))
            b = question.best_so_far
            if b is not None and (best is None or b > best):
                best, stale = b, 0
            else:
                stale += 1
                if stale >= s["patience"]:
                    break
        return finalize_result(question, res)
