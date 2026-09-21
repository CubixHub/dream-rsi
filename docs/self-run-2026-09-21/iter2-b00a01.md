<!-- Dream-RSI self-run 2026-09-21 · iteration 2 · cell b00a01 · judge score 0.979111 · fail_class ok -->

# Proposal

# Proposal (b00a01, iteration 2, round 2 — strengthens parent b00a00)

**Mechanism.** My parent `b00a00` (this attempt's `parent_dir`, score `raw_score=0.968222`) adds a
purely diagnostic `had_selection_pressure`/`contention_summary` field so `dream.py::select()` can
tell an evidence-free tie from a real one, but never *acts* on that label — it only annotates
`selection.json`. I keep the parent's diagnostic untouched and extend it into one bounded,
default-off corrective action: when a dream cycle's own incumbent replay shows zero worlds with
selection pressure, `select()` records which non-incumbent candidates lost only because of that
uninformative tie (`retest_recommended` in `selection.json`); the *next* dream cycle's `start_dream`
(`dream.py:221`), guarded by a new `selection.retest_on_no_pressure` config flag (default `False`,
mirroring `selection.metric`'s existing dict at `config.py:31`), re-evaluates up to
`selection.max_retest` of those already-archived sources (`dream.py:354-359` already copies every
version's `policy.py` to `policies/history/iter_{t:04d}_v{m}.py` unconditionally today) against the
new cycle's fresh frozen worlds via the same `evaluate_version` call every other version uses —
spending zero extra developer/agent calls, only the already-existing replay-cost machinery.

**Evidence this is real, not hypothetical.** I re-read my parent's own evidence in full:
`/Users/danrodd/dream-rsi-self/.dream-rsi/dreams/iter_0001/{v0,v1}/{feedback.md,score.json}` and
`selection.json`, plus the same field in `dream-rsi-jev-demo` and `worker-{codex,dsh,kimi}` — all
5 available iteration-1 dream cycles show `selection.json.note == "retained the incumbent v0"` on
an *exact* tie, and my parent traced the mechanical cause to `config.py:134-136`
(`fallback_branch_count = min(workers, hard_max)` at cold start, so round-1 frontier size can never
exceed worker parallelism `W` by default). I additionally read `dream.py:60-124`
(`evaluate_version`) and confirmed `had_selection_pressure`, as my parent specifies it, is a
property of the *frozen world* (its tree + `task.workers`), not of the policy under test — every
version replayed in the same cycle sees the identical `list_frozen_worlds(task)` — so it can be
computed once, right after `v0` is scored in `start_dream` (`dream.py:221-237`), before any
developer agent call is spent on `v1..v{revisions_m}`. I read `cli.py:146-181` (the dream-phase
step loop) to confirm the exact hook: it already calls `D.select(task, t, log)` only after
`m_next >= task.m` (`cli.py:170,179`) — a `retest_carried_forward` step slots in as one more
condition checked before that call, using integer `m` values continuing the existing sequence, so
`select()`'s `min(m for m, val in scored if val == best_val)` (`dream.py:344-345`) needs no change.

**Why this is not a repeat.** Not a rename: `b01a01` (iteration 1) is the cautionary example —
rewording `b01a00`'s proposal for concision alone was screened as a near-duplicate
(`novelty_p=0.04`, unscored). I instead add a new, testable mechanism (carrying forward an
already-paid-for candidate) built strictly on top of the parent's new field, never touched by any
sibling: `b01a00`(iter2, worker retry) and `b02a00`(iter2, Jev cost logging) are both orthogonal
infrastructure layers; no iteration-1 attempt (`b00a00` `branch_promising`, `b00a01`
`screen.py`/`enrich.py` confidence gating, `b01a00`/`b01a01` static grid widening, `b02a00` judge
composite reweighting, `b02a01` diagnosis-call gating) touches `start_dream`'s candidate seeding or
carries any state across dream cycles at all — every one of them only reshapes a decision *within*
one cycle. This is also deliberately not `b01a00`(iter1)'s fix restated: raising
`fallback_branch_count` changes the *world*, unconditionally, on every cold start, whether or not a
tie is later observed; mine only fires *after* a measured, this-cycle tie is confirmed
evidence-free, is retroactive rather than speculative, and costs nothing when the diagnosis never
fires (which is exactly `b01a00`'s failure mode were it applied here — my parent showed it would
not have prevented this run's own tie).

**Expected benefit / risk.** Benefit: targets the parent's weakest *measured* dimension —
`eval/score.json` shows `impact.unit=0.89` (`confidence=0.67`, probability mass split 0/0.11/0.10/
0.79 across levels) versus `grounding=1.0`, `specificity=1.0`, `invariants≈0.997`, i.e. impact is
the only substantive dimension below the parent's own ceiling. A pure diagnostic cannot move a
system's actual discovered-policy quality; this closes exactly that gap by giving a
demonstrably-tied candidate — in the 5/5 observed cases, one already fully paid for in agent calls
— a second, now-informative chance to win, instead of permanently discarding it on a proven
measurement artifact. Risk: bounded and default-off (`retest_on_no_pressure=False` reproduces
current behavior byte-for-byte); when enabled, cost is capped at `max_retest` extra
`evaluate_version` replay calls (no new agent spend) per cycle, and `select()`'s argmax/tie-break
logic is unmodified — a carried-forward candidate can only be promoted if it now scores strictly
higher under real evidence.


# improvement.md

## Weakness

My parent (`b00a00`, `raw_score=0.968222`) adds `had_selection_pressure`/`contention_summary`
metadata to `dream.py::select()` so an evidence-free tie can be told apart from a real one, but the
mechanism is purely diagnostic: it writes a label into `selection.json` and stops. `eval/score.json`
for that attempt shows every dimension at or near ceiling — `grounding=1.0`, `specificity=1.0`,
`invariants≈0.997`, `testability≈0.987` — except `impact.unit=0.89` (`confidence=0.67`, probability
mass 0/0.11/0.10/0.79 across the four levels), the one substantive gap below the attempt's own
ceiling and, weighted at `3.0`, the largest single contributor to headroom in the composite score.
The reason is structural, not cosmetic: a label that only describes an uninformative tie cannot, by
itself, change which policy the system ends up running. In all 5 iteration-1 dream cycles with
evidence available (this run; `dream-rsi-jev-demo`; `worker-{codex,dsh,kimi}`), `selection.json`
reads `"note": "retained the incumbent v0"` on a tie my parent proved was evidence-free — meaning a
developer-agent-authored candidate that had already consumed a full discovery-agent-call budget
unit was permanently discarded on a measurement artifact, in every observed case, with nothing in
the harness ever revisiting that decision once better evidence becomes available in a later cycle.

## Mechanism

Because `had_selection_pressure` (as my parent defines it, from `probe_batch`'s frontier size vs.
`task.workers`) is a property of the frozen world's tree, not of the policy under test, it is
knowable the moment `v0` is scored, before any revision agent call is spent. In `start_dream`
(`dream.py:221-237`), after `evaluate_version(..., m=0, ...)` returns, compute
`cycle_had_selection_pressure = any(pw.get("had_selection_pressure") for pw in res["per_world"])`
and store it on `ds["cycle_had_selection_pressure"]`. In `select()` (`dream.py:329-368`), when
`winner_m == 0` (incumbent retained) and that flag is `False`, add
`retest_recommended = [f"v{m}" for m, val in scored if m != 0]` to the `sel` dict written to
`selection.json` (alongside the existing `note`/`contention_summary`, never merged into either).
Add a config flag `selection.retest_on_no_pressure` (default `False`) and `selection.max_retest`
(default `1`) to the existing `selection` dict (`config.py:31`). In `cli.py`'s dream-phase step
(`cli.py:146-181`), insert one more condition, checked once per cycle, before the existing
`m_next < task.m` branch and the terminal `D.select(...)` call (`cli.py:170,179`): if the *previous*
iteration's `selection.json.retest_recommended` is non-empty and the flag is set, call a new
`dream.retest_carried_forward(task, t, bump, log)` that, for up to `max_retest` entries, reads the
already-archived source `policies/history/iter_{t-1:04d}_v{m}.py` (written unconditionally today at
`dream.py:354-359`) and evaluates it via the *same* `evaluate_version` call every other version
uses, appending a new integer-`m` entry to `ds["versions"]` — no new agent call, no new file format.

## Expected effect

Targets "discovery quality per discovery-agent call" directly, the paper's first-named objective:
currently a tied, evidence-free elimination throws away 100% of the value of that call (5/5
observed cases); this recovers a second, now-informative evaluation of it at the cost of one extra
replay pass (bounded by `max_retest=1`), zero extra agent spend. Measurable by re-running this run's
own `iter_0001` → `iter_0002` transition with `retest_on_no_pressure=True`: `iter_0002`'s
`dream_state.json["versions"]` should contain one extra entry whose `label` starts with
`carried-forward`, and `selection.json.winner` should be eligible to become that carried-forward
version if its `V` now exceeds the incumbent's under `iter_0002`'s (different, freshly-rolled) grid.

## Invariants

Replay exactness: the carried-forward candidate is scored by the unmodified `evaluate_version`
path against `iter_{t}`'s own newly-frozen worlds, exactly like `v0`/`v1..v{revisions_m}` — no
observation is reused or replayed twice, and no world from a prior iteration is touched. Prefix-only
determinism: `legal_actions()` and `solve()`'s inputs are unchanged; nothing new reaches the policy
under test. No semantic guidance to any prompt: `render_developer_prompt` (`dream.py:184-207`) is
untouched — the carried-forward source is never spawned via an agent call, only replayed, so no
prompt sees it at all. Fail-open: missing `retest_recommended`, a missing history file, or the flag
left at its default all reproduce today's behavior byte-for-byte; `retest_carried_forward` is a
pure addition, never called unless explicitly enabled. Main-loop semantics: this is the one
deliberate, explicitly-argued semantic change — `select()`'s argmax and tie-break (`dream.py:344-345`)
are untouched, but the *candidate pool* `select()` chooses over can now include one prior-cycle
version; justified because the status quo commits to "retained incumbent" on a labeled measurement
artifact in 100% of observed cases, and the new candidate can only win by scoring strictly higher
under a fresh, potentially more-informative replay — it can never be favored over a currently
winning candidate by construction.

## Implementation sketch

`config.py`: +2 keys in the `selection` dict (`config.py:31`). `dream.py`: ~6 lines in `start_dream`
to compute/store `cycle_had_selection_pressure`; ~4 lines in `select()` to compute and write
`retest_recommended`; one new ~20-line function `retest_carried_forward` reusing `evaluate_version`
and the existing `hist_dir` path convention. `cli.py`: one new `if` branch (~8 lines) in the dream
step, mirroring the existing `m_next < task.m` pattern. Total under 45 lines across 3 files, no
schema migration (additive JSON keys only).

## Acceptance test

A/B run: replay this run's own `iter_0001` frozen worlds and `iter_0002` config twice, once with
`selection.retest_on_no_pressure=False` (today's default) and once `True`. Pass criterion: (a) with
the flag off, `iter_0002`'s `dream_state.json`/`selection.json` are byte-identical to a run without
this change; (b) with it on, exactly one extra version appears when and only when `iter_0001`'s
`selection.json.retest_recommended` was non-empty, and `select()`'s winner changes only when that
version's freshly-computed `V` strictly exceeds the current winner's.

## Risks

Default-off, so zero risk to any existing run. Enabled, the only cost is bounded extra replay work
(`max_retest` calls, no agent spend); the only correctness risk — retesting a candidate whose
authored intent no longer matches the current incumbent's structure after intervening revisions —
is bounded by capping the carry-forward to exactly one cycle ahead (never chained further) and by
`evaluate_version`'s own AST gate (`ast_gate.py`) still running on the archived source unchanged.
