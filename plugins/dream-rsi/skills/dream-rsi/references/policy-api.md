# Exploration policy API (what a policy module may use)

```python
from dream_rsi.policy_api import (LLMDesignedMethod, SimResult, _budget_done, _record_curve,
                                  finalize_result, GridPlan, GridPlanningContext)
from dream_rsi.observation_signal import (branch_promising, branch_failed_hard,
                                          probe_improved_vs_parent, probe_improved_vs_baseline)
NAME = "OptimalPolicy"

class OptimalPolicy(LLMDesignedMethod):
    def __init__(self, config=None):
        super().__init__(config)
        self.beta = float(self.config.get("beta", 0.6))     # the ONE knob; fixed within an episode
    def plan_grid(self, context: GridPlanningContext) -> GridPlan: ...
    def solve(self, question, budget=None) -> SimResult:
        question.reset(); res = SimResult()
        while not _budget_done(question, budget):
            prefix = question.observed()                     # dict[cell_id -> Observation]
            batch = ...                                      # ⊆ question.legal_actions(), ≤ max_parallelism
            if not batch: break
            question.probe_batch(batch, on_reveal=lambda _o: _record_curve(res, question))
        return finalize_result(question, res)
```

`question`: `observed()`, `legal_actions()`, `legal_roots()`, `opened_branches()`, `meta(cell)`
(`branch, attempt, parent_id, seq, tags, remaining_depth`), `probe_batch(cells, on_reveal)`,
`baseline_score`, `max_parallelism`, `round_limit`, `rounds_used`; bookkeeping only: `best_so_far`,
`budget_spent`.

`Observation`: `cell_id, parent_id, branch, attempt, score, evaluated, valid, fail_class, error,
delta_vs_baseline, delta_vs_parent, n_valid, n_total`. Success = `evaluated and error is None and
fail_class == "ok"`.

`GridPlanningContext`: `hard_max_branch_count, hard_max_refine_count, max_workers,
fallback_branch_count, fallback_refine_count, history (tuple of live_cycle_manifest dicts),
trace_branch_count, trace_refine_count`.

Allowed imports: the two `dream_rsi` modules + `math, statistics, collections, itertools, functools,
heapq, bisect, dataclasses, typing, enum, operator, fractions, decimal, abc, numbers`. Forbidden (AST gate):
`random`, `os`, `sys`, `open`, `exec`, `eval`, `__import__`, dunder introspection, async.
Sandbox: `python3 -I`, wall/CPU/memory limits from `task.json:policy_limits`.
