<!-- Dream-RSI self-run 2026-09-21 · iteration 1 · cell b00a01 · judge score 0.826556 · fail_class ok -->

# Proposal

# Proposal (b00a01)

**Mechanism.** Confidence-gate the two irreversible `skip: True` decisions in
`dream_rsi_jev/screen.py::screen()` (lines 119-125), and fix a confidence-mislabeling bug in
`enrich.py::failure_triage` that this same investigation uncovered. `client.py`'s `noul(...)`
question type (line 170) is documented and implemented (`MockJevClient.ask`, lines ~122-124;
`client.py` module docstring line 6) to return only `{"type":"noul","noul":p}` — no `confidence`
field exists for it at all, unlike `choice`/`score` which both return `confidence`. Yet
`screen.py::_novelty` (lines 56-80) uses a bare `noul` ("repeat") to set `duplicate`
(`(1.0 - rep) < duplicate_threshold`, line 78) with **zero** confidence check, and `screen()`
skips the attempt outright (`fail_class: "duplicate"`, no score, node never evaluated) whenever
that flag is set and the per-round skip budget allows it (line 119-121) — a coin-flip `rep=0.5`
is treated identically to `rep=0.95`. Replace the `"repeat"` question with a 2-level `score`
("no"/"yes") via one new helper in `client.py`, `binary(instructions)`, reusing the already-shipped
`score()`/`expected_unit()` machinery (lines 178-190) — no new API surface, same one call — so the
answer carries a real `confidence`. Add `novelty.min_confidence` (default 0.6, mirroring
`failure_triage.min_confidence` at `config.py` line 17) and require it in the `duplicate` gate,
falling through to evaluation (fail-open) when under-confident. Apply the identical pattern to
`_speculative`'s `screened_out` (line 107): it already computes a real `score`-type `confidence`
(`a.get("confidence")`, line 104) but never checks it before skipping — add the same gate using a
new `speculative.min_confidence` key.

**Bonus fix (same investigation, same file family).** `enrich.py::failure_triage` (lines 44-49)
asks a `choice` ("fail_class") and a `noul` ("repairable") in one `client.ask` call, then writes
one `"confidence"` key into `metrics.jev.failure` (line 51) sourced from `fc.get("confidence")` —
the fail_class **choice's** confidence. `observation_signal.py`'s sibling attempt `b00a00`
(parent of this attempt) proposes `jev_repairable_p(obs, min_confidence)` reading exactly that
same `failure.confidence` field and treating it as confidence-about-repairability. It isn't: the
model can be 95% sure a failure is a `"timeout"` while being genuinely unsure whether it's
repairable, or vice versa — two different questions sharing one mislabeled field. Converting
`"repairable"` to `binary(...)` gives it its own `confidence`; I add it as a new
`failure.repairable_confidence` key (leaving `failure.confidence` untouched so `enrich.py`'s
existing `override_fail_class` gate, line 55, is unaffected) so any consumer — b00a00's accessor
included, if it lands — reads the right number.

**Why it's not a repeat.** `b00a00`/`b00a01`'s own line reads consumption of an existing
Jev field into `branch_promising`; this instead fixes how that field's confidence is *produced* in
`enrich.py`/`client.py`, and applies confidence-gating to `screen.py`'s destructive skip path,
which no sibling has touched — `b01a00` is cold-start grid sizing (`config.py`/`rollout.py`),
`b02a00` is judge-composite reweighting of `score`-type dimensions in `judge.py` that already had
confidence. Mine is the complementary gap: `noul`-type judgments that structurally have no
confidence, plus one destructive consumer (`duplicate`-skip) and one already-computed-but-unused
confidence (`screened_out`) that neither prior attempt inspected.

**Expected benefit / risk.** Benefit: prevents information loss from low-confidence novelty
judgments (a `duplicate`-tagged node is permanently unevaluated — no score, no learning signal —
so a wrongly-flagged genuine idea silently vanishes from the tree) and from low-confidence
speculative screens, at zero added Jev calls (same questions, richer type) and fixes a latent
data-quality bug that would otherwise silently corrupt `b00a00`'s own mechanism if it merges.
Risk: `min_confidence=0.6` could suppress too many/too few skips versus the old unconditional
threshold; bounded by defaulting fail-open (under-confidence never skips, only reduces skip
*rate*, never adds new skips) and by reusing the same 0.6 constant `failure_triage` already ships.


# improvement.md

## Weakness

`dream_rsi_jev/client.py`'s `noul(instructions, **extra)` question type (line 170) is, by the
module's own documented contract (docstring line 6) and `MockJevClient.ask`'s implementation
(the `t == "noul"` branch), the only Jev answer type with **no `confidence` field at all** —
`choice` and `score` both return one. Two consumers rely on `noul` answers for irreversible
decisions or data that a sibling attempt now depends on:

1. `screen.py::_novelty` (lines 56-80) asks a `noul` ("repeat") and sets
   `duplicate = (1.0 - rep) < duplicate_threshold` (line 78) with no confidence check whatsoever.
   `screen()` (lines 113-121) then returns `{"skip": True, "fail_class": "duplicate"}` whenever
   `duplicate` is set — the node is never evaluated, never scored, permanently absent from the
   tree. A `rep=0.51` (essentially a coin flip) is treated identically to `rep=0.98`.
2. `screen.py::_speculative` (lines 83-108) *does* ask a real `score`-type question
   (`BEATS_LEVELS`) with a genuine `confidence` (`a.get("confidence")`, line 104, recorded as
   `scr["confidence"]`) — but `screened_out = p < min_p` (line 107) never reads it either, so the
   confidence it already pays for is computed and discarded.
3. `enrich.py::failure_triage` (lines 44-56) asks a `choice` ("fail_class") and a `noul`
   ("repairable") in one call, then writes a single `metrics.jev.failure.confidence` (line 51)
   sourced from `fc.get("confidence")` — the **fail_class choice's** confidence, not the
   repairable judgment's. Sibling attempt `b00a00` (this attempt's own parent) proposes
   `jev_repairable_p(obs, min_confidence)` that reads exactly this field as "confidence the
   failure is repairable." It measures a different question. A model can be 95% sure a failure is
   `"timeout"` while genuinely unsure whether a code edit fixes it — the two confidences can
   diverge in either direction, and nothing today can tell them apart.

## Mechanism

Add one helper to `client.py`, `binary(instructions) -> dict`, defined as
`return score(instructions, ["no", "yes"])` (reusing the existing `score()`/`expected_unit()`
machinery, lines 178-190 — no new API surface, same single `client.ask` round trip). Replace the
`"repeat"` question in `_novelty` and the `"repairable"` question in `failure_triage` with
`binary(...)`; read the probability via `expected_unit(answers[...])` instead of `["noul"]`, and
read `answers[...].get("confidence")` for the first time. In `config.py` add
`"min_confidence": 0.6` to the `novelty` and `speculative` feature dicts (mirroring
`failure_triage.min_confidence`, line 17). In `screen.py`, require confidence before skipping:
`duplicate` gains `and (nov.get("repeat_confidence") or 0) >= min_conf`; `screened_out` gains
`and (a.get("confidence") or 0) >= min_conf`. In `enrich.py`, store the repairable judgment's own
confidence as a new key, `failure.repairable_confidence`, leaving `failure.confidence` (the
fail_class choice's) untouched so the existing `override_fail_class` gate (line 55) is unaffected.

## Expected effect

No added Jev calls or latency (same one call per screen/triage, richer answer type) — this is
purely an **evaluator-fidelity** fix, not a cost change. Effect on **discovery quality per call**:
today, any low-confidence "repeat" judgment permanently destroys an attempt (no score recorded,
nothing to learn from); gating removes that failure mode entirely without weakening true-duplicate
detection (skip *rate* only decreases, via fail-open). Measurement: replay `screen.py` decisions
offline over `jev-cache/*.json` entries with cached `noul`/`score` answers (already on disk from
prior runs, e.g. `dream-rsi-jev-demo/.dream-rsi/jev-cache/*.json`), converting cached `noul`
values to a synthetic confidence via `1 - 2*|p-0.5|`-style variance proxy is not needed — this
requires a fresh run since the cache holds no confidence for past `noul` answers; the acceptance
test below is the correct first measurement instead of a retrofit estimate.

## Invariants

*Replay exactness*: unaffected — confidence is recorded once at screen/enrich time into
`eval/jev_*.json`/`score.json` exactly as today's fields are, and revealed unchanged thereafter.
*Prefix-only, deterministic*: unaffected — no change to what data a policy can see or when.
*No semantic guidance into the discovery prompt* (§5.1): unaffected — this touches only the
screener/enricher's own internal gating, never prompt text handed to a discovery agent.
*Fail-open*: this **is** the change — previously ungated skips now default to *not* skipping when
confidence is low or absent (`.get("confidence") or 0`), strictly reducing forced-skip incidents,
never adding new ones. *Main-loop semantics*: for `jev.enabled=False` runs, nothing changes; for
Jev-enabled runs, `duplicate`/`screened_out` become strictly harder to trigger (a deliberate,
narrowly-scoped correction, not a new decision axis) and `failure.confidence`'s meaning is
unchanged (only a new sibling key is added).

## Implementation sketch

`client.py`: +1 function (~2 lines). `config.py`: +2 dict keys. `screen.py`: `_novelty` swaps one
question call and adds one dict key (~4 lines); `_speculative` unchanged except the `screened_out`
line (~1 line); `screen()`'s two skip conditions each gain one `and` clause (~2 lines). `enrich.py`:
`failure_triage` swaps one question call, adds `repairable_confidence` (~3 lines). No schema
migration: `noul` remains defined and usable by any other call site (`feedback.py`'s five
diagnostic questions are untouched — advisory text, not gating decisions, so out of scope here).

## Acceptance test

Unit test in the `dream-rsi-jev` test module: mock `client.ask` to return a `score`-type "repeat"
answer with `score=1` (→ p≈1.0, i.e. "yes, repeat") but `confidence=0.4` (below the 0.6 default).
Assert `_novelty(...)["duplicate"]` is falsy despite `rep` alone exceeding `duplicate_threshold`
(would be `True` under current code), and that `screen()` does not return `skip: True` for that
node. A second case with `confidence=0.9` at the same `score` must still set `duplicate=True` and
skip — proving the gate only removes low-confidence skips, not high-confidence ones. Pass
criterion: both assertions hold.

## Risks

`min_confidence=0.6` is a new tuning surface for two features; bounded by reusing the exact
constant `failure_triage` already ships (no new number invented) and by fail-open semantics (a
miscalibrated threshold only ever under-skips, never over-skips, so the worst case is wasted
evaluator budget on true duplicates, not lost information on false ones — the strictly worse
failure mode today).
