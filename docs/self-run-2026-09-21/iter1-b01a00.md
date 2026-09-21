<!-- Dream-RSI self-run 2026-09-21 · iteration 1 · cell b01a00 · judge score 0.969556 · fail_class ok -->

# Proposal

# Proposal: widen the cold-start bootstrap grid so iteration-1 dream replay can discriminate policies

**Mechanism**: raise the "no history" fallback grid (`config.py` `fallback_branch_count`/
`fallback_refine_count`, consumed by `rollout.py:80-94`) so the frozen world it produces is
strictly larger than the dream-phase replay parallelism (`task.workers`), instead of exactly
equal to it.

**Evidence this is real, not hypothetical**: I read every `dreams/iter_0001/{v0,v1}/score.json`,
`selection.json`, and `runs/iter_0001/{tree.json,rollout_state.json}` under
`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/` and all three
`/Users/danrodd/dream-rsi-worker-{codex,dsh,kimi}/.dream-rsi/`. In all 4, iteration 1's tree has
`grid.reason = "no history: conservative bootstrap from fallback caps"`, `branch_count=2`,
`refine_count=0`, `world_size=2`, `workers=2`, one round, one batch of both cells, and v0/v1 V
identical to 14+ significant digits, `pareto.reward=-0.25` in all 4, `selection.json.note =
"retained the incumbent v0"` in all 4. `scoring.curve_auc` is a step function that only credits
area over `[prev_x, x)` using the *pre-update* `cur`; when the whole world is revealed in the
single final batch (`x=1.0`), both the pre-update and post-update terms are zero, so AUC=0
mechanically, for every policy, regardless of quality.

**Why this isn't a repeat of prior work**: baseline/`b00a00`/`b02a00` (as written so far) are the
placeholder "add logging" proposal or a copy of it; `b02a00`'s in-progress draft targets the Jev
judge's confidence weighting (`dream-rsi-jev/.../judge.py`), a different subsystem. I checked
`docs/EXPANSIONS.md` E1-E18: E12 ("replay pool management") addresses weighting *multiple*
frozen worlds across iterations, not the size/shape of iteration 1's single bootstrap world; E17
is about β1/β2 auto-scaling, unrelated. No existing E-idea addresses the cold-start grid being
sized exactly equal to replay parallelism.

**Expected benefit**: iteration 1's dream phase (the first, and for many projects only, chance to
prove the loop can self-improve) currently has zero ability to select a better v1 over v0 no
matter how good the candidate is. This fix restores that ability at negligible added cost
(+1 online agent call at cold start only).

**Risk**: modest, bounded — only changes a fallback used exclusively when there is no history or
`plan_grid` fails; capped by `hard_max_branch_count`; explicitly configurable back to old
behavior via `grid.fallback_branch_count`.


# improvement.md

## Weakness

The offline dream phase's selection signal is structurally blind at cold start. `dream.py`'s
`select()` picks `argmax` over `evaluate_version`'s `V` (Eq. 1, `scoring.py:replay_score`) or,
with `metric: pareto`, the beta-sweep `reward` (`auc - lambda*parallel_penalty`,
`scoring.py:pareto_reward`). Both depend on how the candidate policy's `solve()` orders and
batches reveals over the iteration's *frozen world* built by the online rollout
(`rollout.py:start_iteration`). When there is no prior-iteration history, that world's shape comes
from `config.py`'s fallback grid: `fallback_branch_count = min(self.workers, hard_max_branch_count)`
(line 135-136) and `fallback_refine_count = min(max(0, self.k1 - 1), hard_max_refine_count)` (line
139-141), consumed in `rollout.py:80-94`. With the demo/worker defaults `workers=2`, this yields
`branch_count=2, refine_count=0` — a world of exactly 2 leaf cells, i.e. `world_size == workers`.

Because the dream-phase replay also uses `task.workers` as its per-round parallelism
(`dream.py:evaluate_version` → `replay.py:replay_world(source, tree, task.workers, ...)`), a world
sized exactly to `workers` lets *any* non-degenerate policy reveal the entire tree in one batch on
round 1, regardless of its decision logic. This collapses `V` to the same number for every version
(`N` and `k` in `replay_score` are forced identical), and makes `scoring.py:curve_auc` return
exactly `0.0` for every policy by construction: it accrues area using the batch's *pre-update*
`cur` over `[prev_x, x)`, and when the whole world is revealed in the single final batch (`x=1.0`),
there is no remaining interval to credit the gain to.

This is confirmed, not hypothesized, across every iteration-1 dream run available: I read all four
— `/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/dreams/iter_0001/{v0,v1}/score.json` and the same
paths under `dream-rsi-worker-{codex,dsh,kimi}`. In every one: `tree.json.grid.reason = "no
history: conservative bootstrap from fallback caps"`, `world_size=2`, one round, one batch of both
cells, `v0.V == v1.V` to 14+ significant digits (e.g. demo: `0.897708` both; codex:
`0.07254551770778882` both), `pareto.reward = -0.25` and `parallel_penalty = 0.5` identically in
all four, and every `selection.json.note = "retained the incumbent v0"` — `select()`'s `_better`
uses strict `>`, so an exact tie always keeps the incumbent. The very first dream cycle of every
fresh project structurally cannot select an improved policy, no matter how good v1's idea is.
`docs/EXPANSIONS.md` E12 addresses weighting multiple worlds *across* iterations, not this
single-iteration bootstrap sizing; no other E-idea covers it.

## Mechanism

Change the two fallback-grid computations in `config.py` so the cold-start world is guaranteed
strictly larger than the replay parallelism that will evaluate it, instead of exactly equal to it.
Add one config key, `grid.cold_start_margin` (default `1`), to `config.py`'s `DEFAULTS["grid"]`
dict. Change `fallback_branch_count` (line 134-136) to:
`min(self.workers + self.cold_start_margin, hard_max_branch_count)` when no explicit
`fallback_branch_count` is set (the explicit-override branch is untouched). `fallback_refine_count`
is left as-is — widening branch_count alone is sufficient because the online/offline harnesses
already cap per-round reveals at `workers` (`rollout.py` batch planning; `replay.py:replay_world`'s
`workers` argument), so `branch_count > workers` mechanically forces ≥2 rounds both online and in
dream-phase replay.

## Expected effect

This targets evaluator fidelity, not discovery-agent prompting or cost — the discovery prompt and
per-node agent-call count are untouched. With `world_size = workers + margin` instead of
`workers`, replay needs ≥2 rounds, so `curve_auc`'s step function gets at least one real interior
point: a policy that reveals its most-promising cell first accrues nonzero area before the second
batch, one that wastes the first round does not. Measurement: rerun the exact iteration-1 setup
from the 4 read runs with `cold_start_margin: 1` and diff `dreams/iter_0001/{v0,v1}/score.json`;
pass criterion below. Rough cost: +1 agent call at cold start only (branch_count 2→3 with
workers=2), a one-time cost paid once per fresh project, not per iteration.

## Invariants

*Replay exactness*: unaffected — this changes how large the world is when first frozen, not how
observations are recorded or replayed; `Observation`s are still written once. *Prefix-only,
deterministic policies*: unaffected — no policy-facing API changes; `branch_count`/`refine_count`
are already inputs a `plan_grid`-driven or fallback grid can vary run-to-run. *No semantic guidance
into the discovery prompt* (§5.1): unaffected — this is a numeric sizing change to
`config.py`/`rollout.py`, nowhere near `dream_rsi`'s question/prompt generation. *Fail-open*:
unaffected — `plan_grid` failures still fall back to this same (now slightly larger) grid; nothing
new can raise. *Main-loop semantics*: this is the one deliberate change worth arguing explicitly —
cold-start-only projects now spend 1 extra online agent call building a marginally bigger
iteration-1 world. This is justified because the alternative, measured today, is that the entire
dream-phase selection mechanism is inert at cold start in 4/4 observed runs; a bounded, one-time,
opt-out-able (`cold_start_margin: 0` restores old behavior) cost is worth restoring the ability to
ever select v1 over v0 on the first cycle.

## Implementation sketch

- `config.py`: add `"cold_start_margin": 1` to `DEFAULTS["grid"]` (~1 line); change
  `fallback_branch_count` property (lines 134-136) to add the margin before the `min(...,
  hard_max_branch_count)` clamp (~2 lines). `fallback_refine_count` unchanged.
- No changes to `rollout.py`, `dream.py`, `scoring.py`, or `replay.py` — they already consume
  `task.fallback_branch_count` generically.
- Migration: purely additive default; existing task configs that don't set `grid.cold_start_margin`
  get the new (safer) behavior automatically; anyone who wants the old exact-tie-prone sizing sets
  `cold_start_margin: 0`. No schema change to `tree.json`/`score.json`.

## Acceptance test

Unit test in `plugins/dream-rsi/tests/` (or wherever `config.py`'s fallback properties are already
covered): with `workers=2, hard_max_branch_count=8, k1=8`, assert
`Task(...).fallback_branch_count == 3` (was `2`) under the new default, and `== 2` when
`cold_start_margin: 0` is set explicitly (regression guard for old behavior). Integration pass
criterion: rerun a fresh cold-start project through iteration 1 with a v1 candidate that reveals
its best cell first vs. one that reveals worst-first; assert their `dreams/iter_0001/{v*}/score.json`
`pareto.auc` values differ (today they are both exactly `0.0`), i.e. the dream phase can
distinguish the two policies at all, where before it categorically could not.

## Risks

A larger cold-start world costs one more online agent call the first time a project runs — bounded
and one-time, and fully reversible via `cold_start_margin: 0`. If `hard_max_branch_count` is
already tight against `workers` (e.g. `workers=8, hard_max=8`), the `min(...)` clamp silently caps
the margin to zero and the fix has no effect for that config; this is a known, visible limitation
(not silent corruption — `tree.json.grid.reason` still records "fallback"), and a follow-up could
log a warning when `workers >= hard_max_branch_count`.
