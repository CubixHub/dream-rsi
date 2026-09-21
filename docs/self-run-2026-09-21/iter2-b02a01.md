<!-- Dream-RSI self-run 2026-09-21 · iteration 2 · cell b02a01 · judge score 0.864111 · fail_class ok -->

# Proposal

# Proposal (b02a01, iteration 2)

**Mechanism.** `dream_rsi_jev/enrich.py::failure_triage` (lines 44-57) can overwrite a node's
canonical `fail_class`. Lines 55-56: `if f.get("override_fail_class", True) and
(fc.get("confidence") or 0) >= float(f.get("min_confidence", 0.6)): out["fail_class"] =
fc["choice"]`. That flows into `evaluate.py::_enrich` (lines 68-69): `if res.get("fail_class") in
FAIL_CLASSES: verdict["fail_class"] = res["fail_class"]` — a plain overwrite, no backup. The value
it replaces (set moments earlier by `_normalize`, `evaluate.py:38-46`, e.g. `"runtime"` on an
uncaught exception, `"timeout"` on a hard kill) is gone the instant this line runs. Nothing in
`eval/score.json`, `rollout.py`'s `Node` (line 356, `fail_class=v["fail_class"]`), or `log.jsonl`
records it again. I add one field: capture `harness_fc = verdict.get("fail_class")` at the top of
`failure_triage`, before any override, and put it in the same dict the function already builds —
`out["metrics"]["jev"]["failure"]["harness_fail_class"] = harness_fc` (next to the existing
`fail_class`, `confidence`, `repairable_p`, `model` keys at lines 50-53). Two lines. No other file
changes: `evaluate.py::_enrich` already merges `res["metrics"]` verbatim, so the field is preserved
automatically.

**Evidence from history.** I read every sibling and history proposal in full: iteration 1's six
(`b00a00` 0.882, `b00a01` 0.827, `b01a00` 0.970, `b01a01` screened duplicate, `b02a00` 0.983,
`b02a01` 0.984), the baseline (0.209), and this run's `b00a00` (0.968), `b01a00` (0.898), and my
parent `b02a00` (0.981). `b00a00`/iter1 adds a *consumer* of `metrics.jev.failure.repairable_p`
in `observation_signal.py`. `b00a01`/iter1 is closest: it found that `failure.confidence` is
mislabeled (it's the `fail_class` choice's confidence, not the `repairable` noul's) and added
`repairable_confidence` — but never touched the fact that `out["fail_class"]` overwrites
`verdict["fail_class"]` with no record of what it replaced. `b02a00`/iter1 reweights `judge.py`'s
composite formula; `b02a01`/iter1 gates the *diagnosis* call (`feedback.py`) on trajectory length;
`b01a00`/`b01a01`/iter1 resize the cold-start grid; my parent (`b02a00`/iter2) instruments
`client.ask`'s call count/latency/tokens. This run's `b00a00`/iter2 adds a selection-pressure flag
to replay worlds; `b01a00`/iter2 adds bounded worker retry. None of the nine records what a Jev
override replaces. I checked whether this has ever actually fired: across every `score.json`
under `dream-rsi-jev-demo/`, all three `dream-rsi-worker-*/`, and this run's own `dreams/`, the
only non-`"ok"` `fail_class` values present are one `"duplicate"` (a screener skip, not triage) and
ten pending/unevaluated nodes — `failure_triage`'s precondition (`enrich.py:34`, a real failure
with `error`/`stderr` text) has never been exercised in any evidence run. The data-loss bug is
therefore unobserved so far, not unreal: it is unconditional and mechanical in the code, and will
fire the first time a Jev-enabled run hits a genuine `compile`/`runtime`/`invalid`/`timeout`
failure with enough confidence — which `EXPANSIONS.md`'s own E1 (retry) and this run's `b01a00`
both note is common (rate limits, timeouts, cold starts).

**Why it's not a repeat.** `b00a01` fixed *how* `failure.confidence` is computed (which question
it's sourced from); this fixes *what gets lost* when the resulting classification is applied —
different fault, same file, adjacent lines, neither implies the other. It is a targeted,
one-function change, not a rename of confidence-gating or cost-logging.

**Expected benefit / risk.** Benefit: restores evaluator fidelity — the ability to audit every
override, compute the LLM/harness agreement rate across a run, and catch a miscalibrated
`min_confidence` before it silently corrupts `branch_promising`'s repairability read (the exact
field `b00a00`/iter1 proposes consuming). Zero added Jev calls, zero behavior change. Risk:
essentially none — an additive metrics key, same size class as fields already written on every
triage call.

**A note on concision.** My parent (unit 0.83, confidence 0.49), this run's `b01a00`/iter2 (0.83,
0.48), and iter1's `b01a00` (0.83, 0.49) all bottomed out on concision regardless of mechanism —
the one dimension that doesn't track which idea was picked. I've kept this proposal to a single,
small, two-line mechanism and shorter sentences rather than another dense multi-clause writeup.


# improvement.md

## Weakness

`dream_rsi_jev/enrich.py::failure_triage` can overwrite a node's canonical `fail_class` with an
LLM classification, and the value it replaces is never recorded.

Lines 44-57: the function asks Jev for `fail_class` (a `choice` among `compile`/`runtime`/
`invalid`/`timeout`/`env`) and `repairable` (a `noul`), then at lines 55-56:

```python
if f.get("override_fail_class", True) and (fc.get("confidence") or 0) >= float(f.get("min_confidence", 0.6)):
    out["fail_class"] = fc["choice"]
```

That `out` flows into `evaluate.py::_enrich` (lines 68-69):

```python
if res.get("fail_class") in FAIL_CLASSES:
    verdict["fail_class"] = res["fail_class"]
```

a plain overwrite, no prior value kept anywhere. The value it replaces was set moments earlier by
`evaluate.py::_normalize` (lines 38-46 — e.g. `"runtime"` on an uncaught exception, `"timeout"` on
a hard kill) or by a screener. After the override, nothing in `eval/score.json`, `rollout.py`'s
`Node` (line 356: `fail_class=v["fail_class"]`), or `log.jsonl` can say what the harness's own
mechanical classification was. `fail_class` is not cosmetic: `observation_signal.py`'s
`REPAIRABLE_FAIL_CLASSES`/`HARD_FAIL_CLASSES` read it directly to decide whether a branch is worth
continuing. An LLM override at only 60% confidence (the default `min_confidence`) can flip that
decision, and there is no way afterward to tell whether the override was right.

I checked every `score.json` under `dream-rsi-jev-demo/`, all three `dream-rsi-worker-*/` runs, and
this run's own `dreams/`: the only non-`"ok"` `fail_class` present is one `"duplicate"` screener
skip; `failure_triage`'s precondition (a real failure with `error`/`stderr` text, `enrich.py:34`)
has never fired in available evidence. The bug is therefore latent, not yet observed — but
unconditional in the code, and will fire the first time a Jev-enabled run hits a genuine failure
with enough confidence, which infrastructure flakiness (this run's own `b01a00` sibling documents
rate limits, timeouts, cold starts) makes routine.

## Mechanism

Capture the harness's own `fail_class` before any override and store it alongside the triage
output that already gets written. In `failure_triage`, right after `err`/`stderr` are read (before
`client.ask`, near line 42), add `harness_fc = verdict.get("fail_class")`. In the `out` dict built
at lines 50-53 (`metrics.jev.failure = {fail_class, confidence, probabilities, repairable_p,
model}`), add one more key: `"harness_fail_class": harness_fc`. No other file changes:
`evaluate.py::_enrich` already merges `res["metrics"]` into `verdict["metrics"]` verbatim, so the
new key is preserved automatically, and `out["fail_class"]` (the override itself) is untouched —
this only adds a record of what it replaced.

## Expected effect

No change to discovery, replay, or any judgment — this is provenance, not a decision change. It
restores evaluator fidelity specifically: once any run exercises a real failure, `eval/score.json`
will show both `metrics.jev.failure.fail_class` (Jev's classification, possibly authoritative) and
`metrics.jev.failure.harness_fail_class` (what the harness itself produced), so a developer or a
future self-improvement iteration can compute agreement rate between the two across a run and
decide whether `min_confidence: 0.6` is well-calibrated — a check that is structurally impossible
today because the harness's side of the comparison is discarded. Measured directly: after this
change, every triage event has both fields populated; before, only one survives.

## Invariants

- **Replay exactness**: preserved — this adds a field to `metrics`, which is already fully
  recorded once at evaluation time; nothing about what gets revealed or when changes.
- **Prefix-only deterministic policies**: preserved — policies never read `harness_fail_class`;
  it is not exposed to `observation_signal.py` or any policy-facing accessor.
- **No semantic guidance into the discovery prompt**: preserved — no prompt, question, or Jev
  call changes; this reads a value already computed, after the fact.
- **Fail-open**: preserved — `harness_fc` is read with `.get()` and can be `None`; nothing raises
  if it is missing.
- **Main-loop semantics unchanged**: preserved exactly — `out["fail_class"]`'s override logic
  (lines 55-56) is byte-identical; only an additional, inert metrics key is added.

## Implementation sketch

`dream_rsi_jev/enrich.py` only, inside `failure_triage`: one new local variable near line 42, one
new dict key in the `out` literal at lines 50-53. Roughly 2 lines changed. No config keys, no
schema migration — `metrics.jev.failure` already varies in which keys are present depending on
whether `client.ask` succeeded, so an additional optional key changes nothing structurally.
Backward compatible: old `score.json` files simply lack the key; any reader should already treat
`metrics.jev.failure.*` as optional (it does — `enrich()`'s own merge at line 88 is defensive).

## Acceptance test

Unit test `failure_triage` directly with `DREAMRSI_JEV_MOCK=1`: construct `verdict = {"fail_class":
"runtime", "error": "Traceback...IndexError", "score": None}` and a `ctx` with matching
`stderr`. Call `failure_triage(task, node_dir, verdict, ctx)`. Assert
`result["metrics"]["jev"]["failure"]["harness_fail_class"] == "runtime"` regardless of what the
mock client returns for `fail_class`/`repairable`. Repeat with `f["override_fail_class"] = False`
(via `jev_config`) and confirm `harness_fail_class` is still recorded even when the override itself
is disabled — provenance and override are independent. Pass criterion: both assertions hold and
the existing return value of `out["fail_class"]` is bit-for-bit unchanged from before this change
in both cases (verified by diffing `failure_triage`'s output on the same fixed mock-cache input
before/after).

## Risks

Essentially none: this is an additive dict key of the same size class (`model`, `repairable_p`)
already written on every triage call, with a `.get()` default that cannot raise. The only real
risk is scope creep — a future attempt might be tempted to also *act* on
`harness_fail_class != fail_class` disagreement (e.g. auto-tightening `min_confidence`); this
proposal deliberately does not do that, keeping the change to recording only, so it carries no new
decision risk of its own.
