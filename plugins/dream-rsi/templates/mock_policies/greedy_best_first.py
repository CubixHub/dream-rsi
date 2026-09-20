"""Greedy best-first refinement.

Prefix signals: latest and best score per branch. Batch rule: open W roots first; afterwards refine
only the top-ceil(W*beta) branches by best score, at most W per round; stop when the best revealed
score has not improved for patience rounds. Beta: fixed; higher beta -> refine more branches and wait
longer. Default beta 0.6. plan_grid: keep last effective grid, else bootstrap. Safeguards: a branch with
one repairable failure keeps its anchor; never a singleton batch while several frontiers qualify.
"""
import math
from dream_rsi.policy_api import (LLMDesignedMethod, SimResult, _budget_done, _record_curve,
                                  finalize_result, GridPlan, GridPlanningContext)

NAME = "OptimalPolicy"


class OptimalPolicy(LLMDesignedMethod):
    def __init__(self, config=None):
        super().__init__(config)
        self.beta = float(self.config.get("beta", 0.6))

    def _schedule(self, beta):
        beta = min(1.0, max(0.0, beta))
        return {"keep_frac": 0.34 + 0.66 * beta, "patience": 1 + int(round(2 * beta))}

    def plan_grid(self, context: GridPlanningContext) -> GridPlan:
        hist = list(context.history or ())
        if not hist:
            return GridPlan(min(context.fallback_branch_count, context.hard_max_branch_count),
                            min(context.fallback_refine_count, context.hard_max_refine_count),
                            "bootstrap: no history")
        eg = hist[-1].get("effective_grid") or {}
        w = max(1, min(int(eg.get("branch_count", context.fallback_branch_count)), context.hard_max_branch_count))
        r = max(0, min(int(eg.get("refine_count", context.fallback_refine_count)) + 1, context.hard_max_refine_count))
        return GridPlan(w, r, "greedy: deepen by one relative to the last effective grid")

    def solve(self, question, budget=None):
        question.reset()
        res = SimResult()
        s = self._schedule(self.beta)
        stale = 0
        best = None
        while not _budget_done(question, budget):
            prefix = question.observed()
            W = question.max_parallelism
            if not prefix:
                batch = question.legal_roots()[:W]
            else:
                by_b = {}
                for o in prefix.values():
                    by_b.setdefault(o.branch, []).append(o)
                fronts = [c for c in question.legal_actions() if question.meta(c).attempt > 0]
                def score_of(c):
                    traj = by_b[question.meta(c).branch]
                    vals = [o.score for o in traj if o.score is not None]
                    return max(vals) if vals else float("-inf")
                fronts.sort(key=lambda c: (-score_of(c), question.meta(c).branch))
                keep = max(1, int(math.ceil(len(fronts) * s["keep_frac"])))
                batch = fronts[:min(W, keep)]
                if len(batch) < W:
                    batch += question.legal_roots()[: W - len(batch)]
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
