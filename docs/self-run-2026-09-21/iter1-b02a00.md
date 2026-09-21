<!-- Dream-RSI self-run 2026-09-21 · iteration 1 · cell b02a00 · judge score 0.983 · fail_class ok -->

# Proposal

# Proposal (b02a00)

**Mechanism:** confidence-weighted composite scoring in the Jev rubric judge (`judge.py`), replacing the
current unconditional weighted mean of per-dimension `unit` scores with a mean weighted by
`weight_i * (floor + (1-floor)*confidence_i)`.

**Evidence from history:** no prior sibling attempts exist yet for this iteration — `b00a00` and
`b01a00` are both unmodified copies of the deliberately-weak baseline (`## Weakness\nThe system does not
log enough...`), with empty `proposal.md`/`eval/score.json`. So there is no local optimum to avoid and no
prior mechanism to differ from; this proposal is grounded directly against the baseline attempt
(`/Users/danrodd/dream-rsi-self/.dream-rsi/baseline/eval/score.json`) and the live Jev demo evidence
(`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/`), per the task's read list.

**Why this and not something else:** I read `judge.py` (feature 3) in full. It calls the client once per
node (one parallel request for all dimensions + gate — cheap, no extra latency) and folds the answers into
`composite = Σ w_i·unit_i / Σ w_i`, discarding `confidence_i` entirely even though every Score answer
carries one. The baseline's own `eval/score.json` in this repo shows `concision.confidence = 0.19`
(probabilities 0.11/0.46/0.43 — nearly a three-way tie) contributing full `weight=1.0` next to
`grounding.confidence = 0.83`. The live demo's baseline note score
(`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/baseline/eval/score.json`) is worse: `concision.confidence
= 0.0` (probabilities 0.34/0.22/0.44, essentially a coin flip over three levels) still gets full weight in
a 4-dimension composite. That is a real, cheap-to-fix evaluator-fidelity gap, not a rename of an existing
idea: none of E1–E18 in EXPANSIONS.md or the six shipped Jev features touch how the composite folds
per-dimension confidence — feature 3 as built simply doesn't use the field feature 6 (`p_beats_parent`)
already relies on for screening.

**Expected benefit:** noisy/uncertain dimensions stop injecting as much variance into the recorded `score`
(which rollout.py reads verbatim and never recomputes), tightening V and making downstream A/B comparisons
between attempts more trustworthy at zero extra Jev cost or latency (same single request as today).

**Risk:** a badly chosen floor could either (a) barely change anything (floor too close to 1) or (b) let a
single high-confidence dimension dominate a rubric where dimensions were meant to be weighted equally by
design intent (floor too close to 0). Mitigated by a moderate default (0.35) and by keeping the raw
unweighted composite recorded alongside for comparison.


# improvement.md

## Weakness

The Jev rubric judge (`plugins/dream-rsi-jev/scripts/dream_rsi_jev/judge.py:60-71`) computes the recorded
`score` as an unconditional weighted mean of per-dimension `unit` values:

```python
for d in rubric["dimensions"]:
    a = answers[d["id"]]
    u = expected_unit(a)
    w = float(d.get("weight", 1.0))
    ...
    acc += w * (u or 0.0)
    total_w += w
composite = acc / total_w if total_w else 0.0
```

Every Score answer also carries a `confidence` (the mass on the modal level — see
`client.py:184-191` `expected_unit` and the `MockJevClient`/real-client answer shape), but `judge()` never
reads it when building `composite`; it is stored in `dims[d["id"]]["confidence"]` purely for a human to
look at later. This is a real gap, not a hypothetical one. Two concrete cases from the read-only evidence:

- This repo's own baseline evaluation
  (`/Users/danrodd/dream-rsi-self/.dream-rsi/baseline/eval/score.json`) shows `concision.confidence = 0.19`
  with probabilities `{"0": 0.11, "1": 0.46, "2": 0.43}` — the judge is nearly torn three ways — yet that
  dimension still gets its full `weight: 1.0` in the composite, the same treatment as `grounding`
  (`confidence 0.83`, `weight 3.0`) and `invariants` (`confidence 0.70`, `weight 3.0`).
- The live demo's baseline note (`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/baseline/eval/score.json`)
  is worse: `concision.confidence = 0.0`, probabilities `{"0": 0.34, "1": 0.22, "2": 0.44}` — a near coin
  flip — still contributes full `weight: 1.0` out of `total_w = 8` to a `raw_score` of 0.242292.

By contrast, feature 6 (`screen.py:100-107`, `_speculative`) already treats a Score answer's `confidence`
as informative (it's recorded alongside `p_beats_parent` and used for downstream diagnostics), so the
judge's blindness to it is an inconsistency within the variant, not a deliberate design choice. Per
`problem.md`'s objectives, this directly hurts **evaluator fidelity**: a dimension the model itself flags
as a coin flip should not move the canonical score (`rollout.py:40-42` reads `eval/score.json["score"]`
verbatim and never recomputes it — whatever `judge()` writes is final for that node for the life of the
run).

## Mechanism

In `judge()`, after computing `u = expected_unit(a)` and `w = float(d.get("weight", 1.0))` for each
dimension, compute an effective weight `w_eff = w * (floor + (1 - floor) * conf)` where
`conf = float(a.get("confidence") or 0.0)` and `floor` is a new config key
`features.judge.confidence_floor` (default `0.35`) read via `jev_config(task)["features"]["judge"]`. Use
`w_eff` in both the numerator (`acc += w_eff * (u or 0.0)`) and the denominator (`total_w += w_eff`) so a
low-confidence dimension is discounted, never inflated, and never allowed to swing the composite by more
than its floor-scaled share. Record both figures on the node: `composite` (confidence-weighted, becomes
`score`/`raw_score` as today) and a new `dims_composite_unweighted` field in
`out["metrics"]["jev"]["judge"]` holding the old plain mean, purely for comparison/debugging — it does not
feed `score`. No new Jev request is issued; `answers` already contains `confidence` from the single
existing `client.ask()` call.

## Expected effect

Zero added Jev calls, so latency and cost per node are unchanged (still one parallel request). Discovery
quality per discovery-agent call is unaffected (the discovery prompt never sees this). The measurable
effect is on evaluator fidelity: for nodes with at least one low-confidence dimension, `score` should move
away from being anchored by a coin-flip dimension and track the confident dimensions more closely. Rough
estimate from the two examples above: on this repo's baseline, `concision`'s `unit=0.66` at `weight 1.0`
of `total_w=13` currently contributes ≈5% of the composite; at `floor=0.35` with `confidence=0.19` its
`w_eff` drops to `1.0*(0.35+0.65*0.19)=0.474`, roughly halving its share to ≈2.6% of the new `total_w`
(≈12.3), while `grounding` (`confidence 0.83`) barely changes (`w_eff = 3*(0.35+0.65*0.83)=3.67`, up from
weight 3). Measured by re-running `dreamrsi-jev-judge` against the same two run directories used above (no
new API key usage — the demo's cached `jev-cache/` answers can be replayed) and diffing `score` before and
after.

## Invariants

Replay exactness: unaffected — `composite` is still computed once, from the same single `client.ask()`
call, at evaluation time, and written once to `eval/score.json`; nothing about *when* or *how often* a
judgment is made changes. Prefix-only deterministic policies: unaffected — this is entirely inside the
evaluator, never inside a policy's `solve()`. No semantic guidance into the discovery prompt: unaffected —
`judge()` has no path into `dream_rsi`'s question-generation code (paper §5.1 concern is untouched).
Fail-open: unaffected — `confidence` missing or `None` degrades to `conf=0.0`, i.e. `w_eff = w*floor`,
which still yields a valid (if maximally discounted) composite rather than raising; the existing
`gate`/`no_artifact`/`invalid` early-returns in `judge()` are untouched. Main-loop semantics unchanged:
`plugins/dream-rsi` is not touched at all; this is scoped entirely to `dream-rsi-jev`'s optional judge
feature, itself only active when a task opts into `rubric.json`.

## Implementation sketch

- `plugins/dream-rsi-jev/scripts/dream_rsi_jev/config.py`: add `"judge": {"rubric": "rubric.json",
  "confidence_floor": 0.35}` to `DEFAULTS["features"]` (currently just `{"rubric": "rubric.json"}`, line
  31). ~1 line.
- `plugins/dream-rsi-jev/scripts/dream_rsi_jev/judge.py`: in `judge()` (lines 60-71), read
  `floor = float(feature(task, "judge").get("confidence_floor", 0.35))`; compute `w_eff` per dimension as
  above; also accumulate the old-style `acc0/total_w0` for `dims_composite_unweighted`; write it into
  `out["metrics"]["jev"]["judge"]`. ~15 lines changed/added, no new imports (`feature` is already imported
  from `.config`).
- No schema migration needed: old `eval/score.json` files remain valid (readers only ever consumed
  `score`); new field is additive. No change to `plugins/dream-rsi-jev/tests/` fixtures' expected keys
  beyond adding assertions for the new field.

## Acceptance test

Unit test in `plugins/dream-rsi-jev/tests/`: construct a 2-dimension rubric with `weight=1` each, mock the
client (already supported via `DREAMRSI_JEV_MOCK`) to return dimension A at `confidence=0.9` near unit 1.0
and dimension B at `confidence=0.05` near unit 0.0 (achievable by choosing a `state`/question seed that
hashes to the desired mock answer, or by monkeypatching `MockJevClient.ask`). Assert the confidence-weighted
`composite` is closer to A's unit value than the plain mean `(A+B)/2` would be, and that
`dims_composite_unweighted` still equals the old plain-mean formula bit-for-bit (regression guard). Pass
criterion: both assertions hold, and the full existing Jev test suite (11 tests) still passes unchanged.

## Risks

A badly chosen `floor` either does nothing (too close to 1.0) or lets one confident dimension dominate a
rubric whose weights were hand-tuned assuming equal treatment (too close to 0.0); bounded by shipping a
conservative default (0.35, i.e. even a zero-confidence dimension keeps 35% of its nominal weight) and by
making it a per-task config key so a rubric author can set `confidence_floor: 1.0` to fully recover today's
behavior. A second risk is that the real `jev-latest` model's `confidence` is itself miscalibrated
(over/under-confident); this proposal doesn't fix that — it only stops today's code from ignoring the
signal outright — and the acceptance test's regression guard (`dims_composite_unweighted`) keeps the old
number visible for a human to sanity-check against.
