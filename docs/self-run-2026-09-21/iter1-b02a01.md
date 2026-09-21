<!-- Dream-RSI self-run 2026-09-21 · iteration 1 · cell b02a01 · judge score 0.983667 · fail_class ok -->

# Proposal

# Proposal (b02a01)

**Mechanism:** gate Jev's feature 4 ("Trajectory diagnosis", `dream_rsi_jev/feedback.py:feedback()`) on
trajectory length. Add `features.diagnosis.min_rounds` (default 2) and skip the per-world `client.ask()`
call entirely — replacing it with a static skip note in `feedback.md` — whenever a replayed world's trail
has fewer rounds than that, since none of the five diagnosis categories (`serial_batches`,
`premature_stop`, `over_pruning`, `wasted_probes`, `starved_repairable`) can be structurally exhibited in
a single-round, whole-world reveal.

**Evidence this is real, not hypothetical:** I read every sibling's `proposal.md` and matching
`eval/score.json` in `attempts_dir` (`b00a00` 0.882, `b01a00` 0.970, my parent `b02a00` 0.983) plus the
baseline (0.209). I re-read `docs/VARIANT-JEV.md`'s six-feature table and its "Principle" section (rule 1
vs rule 2), and `dream_rsi_jev/feedback.py`, `judge.py`, `config.py`, `screen.py`, `enrich.py`,
`candidate_screen.py`, `client.py` in full — not just the two files my ancestors touched
(`observation_signal.py`, `rollout.py`/grid, `judge.py`). The weakness is grounded directly in run
evidence: `/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/dreams/iter_0001/{v0,v1}/feedback.md` both show a
single-round `iter_0001` trajectory (`world_size=2 == workers=2`) and byte-identical Jev diagnosis
probabilities (0.07/0.05/0.08/0.08/0.16) for two structurally unrelated policies — proof the call was
paying for a judgment about trajectory shape, not policy quality, in a case where the shape allows only
one answer.

**Why this isn't a repeat of prior work:** `b00a00` targets `observation_signal.py`'s static
`REPAIRABLE_FAIL_CLASSES` tuple (main-loop `rollout.py` decision helper, feature 1's recorded field).
`b01a00` targets the cold-start bootstrap grid size in `config.py`/`rollout.py` (main loop, world
construction). My parent `b02a00` targets `judge.py`'s composite-scoring formula (feature 3, ignores
`confidence` when averaging rubric dimensions). All three are real, distinct mechanisms in different
subsystems; none touches feature 4 (`feedback.py`) or its cost/gating logic at all. This proposal is a
fourth, structurally different mechanism: it doesn't change what any judgment *means* (unlike b00a00's
fail-class override or b02a00's composite reweighting) or what gets *explored* (unlike b01a00's grid), but
whether an already-well-scoped, already-sanctioned Jev call happens at all, based on a structural
precondition of the world being replayed. Per the task's instruction to favor a structurally different
mechanism when a direction is well-covered: my parent (b02a00) already scores 0.983, very close to ceiling
on every dimension it doesn't already max out, with no textual judge feedback available to target a
specific residual defect (only probabilities, no reasons) — so a further micro-tweak to the same formula
risks diminishing, hard-to-ground returns, whereas this is untried ground with its own concrete evidence.

**Expected benefit / risk:** Benefit: strictly fewer Jev calls (evaluator cost/latency) with zero loss of
signal in the demonstrated case (the skipped calls' own output was already uninformative noise below both
the "defect" and "absent" thresholds the developer is told to use), and `feedback.md` becomes more honest
about when a diagnosis is structurally impossible rather than reporting spurious-precision probabilities.
Risk: an overly high `min_rounds` could suppress a legitimately short-but-informative diagnosis; bounded by
a conservative default (2, the theoretical floor), full per-task configurability, and an explicit
`min_rounds=0` escape hatch that exactly reproduces current behavior.


# improvement.md

## Weakness

Feature 4 (`plugins/dream-rsi-jev/scripts/dream_rsi_jev/feedback.py`, `feedback()`, lines 36-58) issues
one Jev `client.ask()` call per replayed world per dream version, unconditionally, for five Noul
questions (`DIAGNOSES`, lines 12-18: `serial_batches`, `premature_stop`, `over_pruning`, `wasted_probes`,
`starved_repairable`). Every one of these questions requires a multi-round trajectory to be structurally
answerable — `serial_batches` compares batch sizes *across rounds*, `wasted_probes` needs "several rounds"
of plateau, `over_pruning` needs a *later* attempt recovering an earlier abandonment, `starved_repairable`
needs a branch never revisited. None of that can exist in a single-round trajectory that reveals the whole
world at once, yet `feedback()` never checks trajectory length before spending the call.

Concrete evidence: `/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/dreams/iter_0001/v0/feedback.md` and
`v1/feedback.md` both show `- round 1: batch ['b00a00', 'b01a00'] → revealed [...]; best after ...` — one
round, `world_size=2 == workers=2`. Their "Jev diagnosis" tables are byte-identical:
`serial_batches=0.07, premature_stop=0.05, over_pruning=0.08, wasted_probes=0.08, starved_repairable=0.16`
for both v0 (the shipped baseline "parallel refining" policy) and v1 (a structurally different "Portfolio
exploration policy with trajectory-based ranking"). Two policies with unrelated mechanisms produced
identical diagnosis probabilities because the diagnosis is answering a question about trajectory *shape*,
not policy *quality*, and the shape here permits only one answer. That is a real, non-hypothetical cost
(one Jev request per world per version, `client.calls` incremented, real latency and $ under the live
`jev-latest` model) paid for zero differentiating signal — directly hurting the paper's "evaluator
fidelity/latency/cost" objective, distinct from the composite-weighting gap (`judge.py`, unrelated feature
3) already targeted by this branch's own b02a00 attempt.

## Mechanism

In `feedback()`, before calling `client.ask()` for a given world, check the length of that world's
already-recorded trail: `n_rounds = len(world.get("trail", []))`. If `n_rounds < min_rounds` (new config
key `features.diagnosis.min_rounds`, default `2` — the minimum any of the five categories could
structurally require), skip the Jev call for that world and record a plain deterministic skip note instead
of a judgment row: `rows.append((wname, {"skipped": f"{n_rounds} round(s) revealed (< min_rounds={min_rounds}); diagnosis categories require a multi-round trajectory"}))`. The render loop gets one new branch
to print that note in place of the five probability columns. `min_rounds=0` fully recovers today's
behavior.

## Expected effect

Zero effect on discovery quality per discovery-agent call (feature 4 never touches policy execution) and
zero effect on the judge's `score`/composite (feature 3, untouched). The effect is on evaluator cost and
feedback fidelity: for every world/version pair below `min_rounds`, one Jev request is avoided entirely.
On the one live jev-enabled example available, this saves 2 of the run's Jev diagnosis calls (v0 and v1,
both 1-round) at zero loss — both calls' output was already below the "likely defect" threshold (p≥0.6)
and near the "absent" threshold (p≤0.3), i.e. uninformative noise. Measured by diffing `client.calls`
(or a cheap wrapper counting `.ask()` invocations) before/after over the same frozen worlds, and by
confirming `feedback.md`'s diagnosis section reports "skipped" instead of a numeric row for the 1-round
case.

## Invariants

Replay exactness: unaffected — `feedback()` only reads already-written `replay/*.json` trail data after
`evaluate_version()`'s replay is complete; nothing about what or when an observation is recorded changes.
Prefix-only deterministic policies: unaffected — feature 4 has no path into `solve()`/`plan_grid()`.
No semantic guidance in the discovery prompt: `docs/VARIANT-JEV.md`'s own principle (line 16) distinguishes
"a judgment made at evaluation time... or... between-round feedback for the policy developer" (rule 1,
which is exactly what feature 4 is) from "injected into the discovery prompt" (rule 2, the online
per-round decision inside a policy). This change only reduces how much of that already-sanctioned,
already-existing developer feedback gets generated — strictly conservative, not a new injection point.
Fail-open: for worlds that fail the gate, no client call is attempted, so nothing can raise; for worlds
that pass it, the existing `except JevError` path is untouched. Main-loop semantics unchanged:
`plugins/dream-rsi` core is not touched; only `dream-rsi-jev`'s optional feature 4.

## Implementation sketch

- `config.py`: add `"min_rounds": 2` to `DEFAULTS["features"]["diagnosis"]` (currently `{"enabled": True}`,
  line 33). ~1 line.
- `feedback.py`: import `feature` alongside `jev_config, enabled` (currently only those two, line 9); in
  `feedback()` read `min_rounds = int(feature(task, "diagnosis").get("min_rounds", 2))`; move the
  `n_rounds` check immediately after `world = read_json(wj)` (before building `tree`/`state`, saving that
  work too) and `continue` to the next world with a skip row when short. In the render loop (`for wname, d
  in rows:`), add `elif "skipped" in d: lines.append(f"| {wname} | (skipped: {d['skipped']}) |")` beside
  the existing `"error"` branch. ~12 lines changed/added, no new imports.
- No migration: `feedback.md` is regenerated fresh on every `evaluate_version()` call and never parsed
  downstream (`render_developer_prompt` concatenates it as opaque text), so the table-shape change is safe.

## Acceptance test

In `plugins/dream-rsi-jev/tests/`, add a fixture `replay/<world>.json` with a 1-round `trail` (mirroring
the demo's shape) and one with a 2-round `trail`. With `DREAMRSI_JEV_MOCK=1` and
`features.diagnosis.min_rounds=2`, call `feedback()` and assert: (a) for the 1-round world the returned
markdown contains "skipped" and no numeric row for any `DIAGNOSES` id, and the mock client's `.calls`
counter is unchanged; (b) for the 2-round world a numeric row is present and `.calls` increments by 1.
Pass criterion: both hold, and the existing Jev test suite still passes unchanged.

## Risks

A `min_rounds` set too high could suppress a genuinely informative short diagnosis; bounded by the
conservative default (2, the theoretical floor for any category to apply) and full per-task
configurability, with `min_rounds=0` an explicit escape hatch to today's behavior. A policy whose world
always converges in one round (by task design) never gets diagnosis feedback — but the evidence above
shows that feedback was already indistinguishable noise in exactly that case, so nothing measurable is
lost. The skip note is static text with no model call, so it cannot itself add evaluator noise or cost.
