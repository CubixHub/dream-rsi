<!-- Dream-RSI self-run 2026-09-21 · iteration 2 · cell b00a00 · judge score 0.968222 · fail_class ok -->

# Proposal

# Proposal (b00a00, iteration 2)

**Mechanism.** Record, per replay round, whether the policy actually faced a choice — i.e.
whether the legal frontier (`Question.legal_actions()`, `question.py:123-129`) exceeded worker
parallelism (`Question.max_parallelism`, `question.py:148-149`) — and surface it as a
`had_selection_pressure` flag on every replayed world and on `dream.py`'s `select()` note, purely
as diagnostic metadata. This is a measurement fix to the *evaluator*, not a change to grid sizing
or to any decision rule.

**Evidence this is real, not hypothetical.** I read `/Users/danrodd/dream-rsi-self/.dream-rsi/dreams/iter_0001/{v0,v1}/{feedback.md,score.json,policy.py}`
and `selection.json` in full — this run's *own* iteration-1 dream cycle, not an older demo. v0
(the paper's baseline policy, 47 lines) and v1 (the developer's "adaptive prefix-only" policy,
~140 lines: Jev-aware portfolio ranking by `p_beats_parent`/`novelty_p`, a guaranteed-recovery
slot, stall detection, anchor margins) are materially different implementations. Yet their
`feedback.md` tables are byte-identical: `V=0.9387` for every one of the six beta-sweep rows
(0.0-1.0), identical `pareto.auc=0.4996`, identical `pareto.reward=0.3329`, and an identical
decision trace — `round 1: batch ['b00a00','b01a00','b02a00']`, `round 2: batch
['b02a01','b01a01','b00a01']` — for both policies. `selection.json` records `"note": "retained
the incumbent v0"` on an exact tie. Tracing why: `config.py:134-136` defines
`fallback_branch_count` as `min(self.workers, hard_max_branch_count)` — by construction, round-1
root count can never exceed `W`. This run's world has `branch_count=3=workers=3`,
`refine_count=1`, `world_size=6`. At round 1 there are exactly 3 legal roots for 3 slots (no
selection); at round 2 each root's one child is the only frontier, again exactly 3 for 3 slots.
Neither policy's ranking/pruning logic was ever exercised — `probe_batch`
(`question.py:171-188`) never receives more legal candidates (`legal_actions()`) than
`max_parallelism`, so `frontiers[:W]`-style truncation in both policies is a no-op both rounds.

**Why this is not a repeat.** `b01a00`/`b01a01` (this run's own iteration-1 history, scored
0.9696/duplicate) diagnosed a *different* condition in a *different* repo's run
(`dream-rsi-jev-demo`): `world_size == workers` (`branch_count=2`, `refine_count=0`,
1 round, mechanically AUC=0 because `curve_auc`, `scoring.py:47-63`, only credits area before the
single reveal). Their fix — raise `fallback_branch_count`/`fallback_refine_count` so
`world_size > workers` — does not address my case: here `world_size=6 > workers=3` already,
`rounds=2`, `AUC=0.4996 != 0`, yet the tie is still exact, because the two different bootstrap
scoping choices they didn't distinguish. `b01a00`'s own criterion (world_size vs. workers) is
*satisfied* in this run and would not have flagged it — I verified `config.py` still ships the
unmodified default (`fallback_branch_count=None`), so nothing about the observed tie is an
artifact of `b01a00`'s fix having been half-applied. I also checked `jev-demo`'s own
`runs/iter_0001/tree.json` grid (`branch_count=2, refine_count=0`) and confirmed my proposed
detector (frontier > W at any round) flags *both* known shapes of degenerate world under one
measurement, unlike a grid-size heuristic tuned to one shape. This is a structurally different
layer of the system than any of the six iteration-1 attempts: `b00a00`/`b00a01` touch
`observation_signal.py`/`screen.py` (online-loop repairability/skip decisions); `b01a00`/`b01a01`
touch grid *sizing*; `b02a00`/`b02a01` touch the Jev judge composite and diagnosis-call gating.
None touches `question.py`'s trail, `replay.py`'s per-world result, or `dream.py::select()`'s
tie-reporting — the layer where a tie is *consumed* and acted on.

**Expected benefit / risk.** Benefit: the harness currently cannot distinguish "these two
policies are equally good" from "this replay world never tested either policy's judgment" —
5 of 5 iteration-1 dream cycles I have evidence for (this run, plus the 4 `b01a00` read:
`jev-demo`, `worker-{codex,dsh,kimi}`) show exactly this pattern. A near-zero-cost (pure
arithmetic on already-collected data, zero extra agent/evaluator calls) diagnostic turns every
future silent tie into a labeled, actionable signal, rather than deploying a policy no evidence
supports as an improvement. Risk: none to selection outcomes (purely additive field); the only
risk is a false sense that fixing grid sizing alone (per `b01a00`) is sufficient, which this
proposal's own evidence disproves — worth stating explicitly as a benefit, not a risk, of shipping
the measurement.


# improvement.md

## Weakness

The dream-phase replay evaluator cannot tell "two policies scored the same because they are
equally good" from "this replay world never gave either policy a real choice to make." This
run's own iteration-1 dream cycle exhibits the failure directly:
`/Users/danrodd/dream-rsi-self/.dream-rsi/dreams/iter_0001/v0/feedback.md` and `v1/feedback.md`
are byte-identical on every measured quantity — `V=0.9387` for all six beta-sweep rows (0.0-1.0),
`pareto.auc=0.4996`, `pareto.reward=0.3329`, and an identical two-round decision trace — despite
v0 being the 47-line paper baseline and v1 being a ~140-line Jev-aware portfolio policy with
ranking, a guaranteed recovery slot, and stall detection. `selection.json` reads `"note":
"retained the incumbent v0"`. The root cause: `config.py:134-136` sets
`fallback_branch_count = min(self.workers, hard_max_branch_count)`, so round-1 root count can
never exceed worker parallelism `W`. This run's world has `branch_count=3=workers=3,
refine_count=1` — at round 1 there are exactly 3 legal roots for 3 slots, and at round 2 each
root's single child is again exactly 3-for-3. `Question.probe_batch` (`question.py:171-188`)
never sees `legal_actions()` (`question.py:123-129`) exceed `max_parallelism`
(`question.py:148-149`), so both policies' selection/pruning logic is structurally a no-op both
rounds. This is a *different* condition than the one `b01a00`/`b01a01` (this run's iteration-1
history, score 0.9696) diagnosed: their world had `world_size == workers` (one round, mechanically
zero AUC). Here `world_size=6 > workers=3`, two rounds, nonzero AUC — their fix (raise
`fallback_branch_count` so total world size exceeds workers) is already satisfied and would not
have caught this. The general defect is unmeasured: nothing in `score.json`, `feedback.md`, or
`select()` ever records whether a replay actually exercised the policy under test.

## Mechanism

Add one derived field, no new state: in `Question.probe_batch` (`question.py:171-188`), where
`legal = set(self.legal_actions())` is already computed at line 173, record
`"frontier": len(legal)` in the trail entry appended by `_probe_replay` (`question.py:201-203`).
In `replay.py:replay_world` (lines 9-38), compute
`had_selection_pressure = any(t.get("frontier", 0) > workers for t in r.get("trail", []))` and
add it to the returned dict (alongside `"eff_seq_rounds"`, line 36). In `dream.py:evaluate_version`,
add it to the per-world `pw` dict (`dream.py:70-73`) and to the `feedback.md` per-world table
(`dream.py:149-154`, one new column). In `dream.py:select()` (lines 329-368), after computing
`note` (lines 344-350), add a separate, non-mutating field
`contention_summary`: `"exercised"` if any scored version's `per_world` entries show
`had_selection_pressure=True` for every world, `"no world exercised policy selection (frontier
<= workers every round)"` otherwise, written into `selection.json` alongside — never into —
`note`.

## Expected effect

Zero added evaluator or agent calls: this is arithmetic on data `probe_batch` and `replay_world`
already produce. Effect is on evaluator fidelity, not V itself: every tie or near-tie becomes
labeled as trustworthy or untrustworthy evidence. Measured against the 5 iteration-1 dream cycles
with evidence available (`this run`; `dream-rsi-jev-demo`; `worker-{codex,dsh,kimi}`, all read by
`b01a00`), `had_selection_pressure` would be `False` for all 5 — quantifying, for the first time,
that 100% of observed cold-start selections so far were made on evidence-free replays. Measurable
by re-running this run's own `dream select` against the existing `iter_0001` world/policies and
checking the new field appears and reads `False`, then against a synthetic world with
`branch_count > workers` and checking it reads `True`.

## Invariants

Replay exactness is untouched: no new observation is created or re-recorded, only one integer
derived from the frontier at decision time and appended to trail/report metadata already written
per round. Prefix-only determinism is untouched: `legal_actions()`'s return value and the
information available to `solve()` are unchanged; the new field is written by the harness after
`probe_batch` returns, never fed back into the policy. No semantic guidance is added to any
discovery-agent prompt — this is dream-phase harness/report code, not `_policy_child.py` or a
prompt template. Fail-open: absence of `frontier` in an older trail (e.g. online mode, which does
not populate `self._trail` at all — `_probe_online`, `question.py:209+`) makes
`had_selection_pressure` default to `None`/unknown, never blocking evaluation or selection.
Main-loop semantics unchanged: `select()`'s argmax and tie-break (lowest `m`, lines 344-345)
are untouched; `contention_summary` is a new, separate field, never merged into `note`.

## Implementation sketch

`question.py`: +1 line in `_probe_replay`'s trail dict. `replay.py`: +2 lines (compute + include
`had_selection_pressure`). `dream.py`: +1 line in the `pw` dict, +1 column in the feedback table,
+4-6 lines in `select()` to compute and write `contention_summary`. No new files, no schema
migration (additive JSON keys only, ignored by any existing reader). Total: under 20 lines across
3 files. No config keys needed — `workers` is already available at every call site touched.

## Acceptance test

Unit test in the style of existing `question.py` tests: build a `DiscoveryTree` with
`branch_count == workers`, `refine_count >= 1` (reproducing this run's exact shape); run any two
distinct mock policies through `replay_world`; assert both results have
`had_selection_pressure == False` and identical `V`. Then rebuild with `branch_count = workers + 1`;
assert `had_selection_pressure == True` for a policy that ranks by score. Pass criterion: the flag
matches frontier-vs-`W` ground truth in both cases, and `select()`'s `winner`/`note`/`V` values are
byte-identical to current output on both worlds (proving zero behavior change).

## Risks

Purely additive, so no risk to selection correctness. The main risk is scope creep — someone
reading `contention_summary="no selection pressure"` might assume the fix is to always widen the
grid (as `b01a00` did), when the evidence here shows that alone is insufficient (`b01a00`'s own
criterion was already satisfied in this run's tie). Mitigated by stating this explicitly in the
field's own report text and treating grid-sizing as a separate, already-attempted lever.
