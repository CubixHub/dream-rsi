<!-- Dream-RSI self-run 2026-09-21 · iteration 1 · cell b00a00 · judge score 0.882222 · fail_class ok -->

# Proposal

# Proposal

**Mechanism.** `dream_rsi/observation_signal.py` (the only exploration-policy-facing helper
module the AST-gated sandbox permits — `_policy_child.py:40`, `ast_gate.py:13`) still classifies
repairability with a static tuple, `REPAIRABLE_FAIL_CLASSES = ("compile", "runtime", "invalid",
"timeout", "no_artifact")` (line 6), even on Jev-enabled runs where every failed node already
carries a calibrated `repairable_p` with a confidence score in `Observation.metrics["jev"]
["failure"]` (written by `dream_rsi_jev/enrich.py:52`). Add one small accessor,
`jev_repairable_p(obs, min_confidence=0.6)`, and use it in `branch_promising`'s tail check
(currently `fc == "ok" or fc in REPAIRABLE_FAIL_CLASSES`, lines ~38–40) in preference to the
static tuple, falling back to today's behaviour when the field is absent or under-confident.

**Evidence from history.** Only the baseline (`add more logging`, score 0.209, dimension scores:
grounding 0.17, invariants 0.30) exists as prior art in this run; both sibling attempts (`b01a00`,
`b02a00`) are still unmodified copies of the baseline with no `proposal.md`/`eval` yet, so there
is nothing else to differentiate against. I read `docs/VARIANT-JEV.md`, `EXPANSIONS.md` (E1–E18,
none touch `observation_signal.py` or failure triage), `SPEC.md` S5/S6, `observation_signal.py`,
`_policy_child.py`, `ast_gate.py`, `dream_rsi_jev/enrich.py`, `feedback.py`, and
`templates/policy_baseline.py`/`mock_policies/wide_then_prune.py` for actual call sites. The gap
is explicit in the variant's own live-validation note: the developer's v1 policy had to hand-roll
reads of `p_beats_parent`, `novelty_p`, `mechanism`, `repairable_p` in its "portfolio rule"
because no canonical helper exists — exactly the ad hoc, ungoverned pattern this proposal removes
for the repairability case specifically.

**Why it's not a repeat.** The baseline is a content-free "add logging" proposal touching
`cli.py`; this is a targeted, single-function change to a decision helper, grounded in a specific
schema (`metrics.jev.failure.repairable_p`) and a specific call site, with a stated fallback and
a unit test showing the before/after decision flips. No sibling has proposed anything yet.

**Expected benefit / risk.** Benefit: branches Jev is confidently calling unrepairable (e.g. a
`timeout` that is really a resource-limit dead end, previously kept alive by the static tuple)
close sooner, and branches Jev is confident are repairable despite an unlisted `fail_class` are
kept alive — both redirect discovery-agent calls away from doomed branches without spending any
extra agent or evaluator calls, since the signal is already recorded. Risk: a miscalibrated
`repairable_p` on an unfamiliar domain could override a correct static classification; bounded by
reusing the same 0.6 confidence gate the enricher itself already uses to override `fail_class`,
and by exact fallback to current behaviour whenever the field is missing or under-confident.


# improvement.md

## Weakness

`dream_rsi/observation_signal.py` is the *only* module (besides `policy_api`) a Jev-enabled
exploration policy is allowed to import: `_policy_child.py:40` and `ast_gate.py:13` restrict the
sandboxed `solve()` to `dream_rsi.policy_api`, `dream_rsi.observation_signal`, and a stdlib
whitelist. Yet its repairability check is still a static tuple —
`REPAIRABLE_FAIL_CLASSES = ("compile", "runtime", "invalid", "timeout", "no_artifact")`
(`observation_signal.py:6`) — used verbatim in `branch_promising`'s tail check
(`return fc == "ok" or fc in REPAIRABLE_FAIL_CLASSES`, lines 38-40). It never looks at
`obs.metrics` at all, even though every failed node on a Jev-enabled run already carries a
calibrated `repairable_p` with a `confidence`, written once at evaluation time into
`Observation.metrics["jev"]["failure"]` by `dream_rsi_jev/enrich.py:52` (`"repairable_p": rep`),
and `VARIANT-JEV.md`'s own feature table (row 1) documents that `fail_class` is "overridden when
confidence ≥ min_confidence (0.6)" — i.e. the variant already treats this exact signal as
authoritative enough to override the crude class label, just not inside the one shared helper
policies actually call.

The gap is not hypothetical: `VARIANT-JEV.md`'s "Live validation" section records that the
developer's own v1 policy "used the Jev observations (`p_beats_parent`, `novelty_p`, `mechanism`,
`repairable_p`) in its portfolio rule" — meaning a real policy author had to hand-roll defensive
nested-dict reads (`obs.metrics.get("jev", {}).get("failure", {}).get("repairable_p")`) inline,
ungoverned by any schema, because no canonical accessor exists. That run "tied v0 on this
two-node world," too small a sample to credit or blame the signal, but it shows the ad hoc pattern
already happening in practice. Meanwhile the one canonical helper that conceptually owns this
decision (`branch_promising`) silently gives a worse answer than the data already sitting on the
same `Observation` it was handed — a `timeout` (in the static "repairable" set) that Jev is 90%
confident is a dead end still reads as promising, and a failure outside the static set that Jev
is confident *is* repairable is never credited.

## Mechanism

Add one small, pure accessor to `observation_signal.py`:

```python
JEV_MIN_CONFIDENCE = 0.6  # matches enrich.py's own fail_class override threshold

def jev_repairable_p(obs, min_confidence=JEV_MIN_CONFIDENCE):
    j = (getattr(obs, "metrics", None) or {}).get("jev") or {}
    f = j.get("failure") or {}
    p, c = f.get("repairable_p"), f.get("confidence")
    if p is None or c is None or c < min_confidence:
        return None
    return float(p)
```

Change `branch_promising`'s tail check from `fc == "ok" or fc in REPAIRABLE_FAIL_CLASSES` to:

```python
rp = jev_repairable_p(last)
return fc == "ok" or (rp >= 0.5 if rp is not None else fc in REPAIRABLE_FAIL_CLASSES)
```

When Jev is absent, disabled, or under-confident, `rp is None` and behaviour is byte-identical to
today. `branch_failed_hard` and `REPAIRABLE_FAIL_CLASSES` itself are left untouched — this is one
targeted call-site fix, not a rewrite of the module.

## Expected effect

No new Jev requests (zero added latency/cost — the field is already recorded), no change to
discovery-agent prompting, so this affects neither the paper's discovery-prompt-fidelity concern
nor evaluator cost. The effect is on **discovery quality per discovery-agent call**: branches
`branch_promising` currently misjudges spend a discovery-agent call refining a doomed branch (Jev
confidently says unrepairable but the static tuple says try again) or drop a branch prematurely
(Jev confidently says repairable but the class isn't in the tuple). Every corrected case redirects
one round's worth of agent calls toward a branch actually worth exploring, at the same total
budget. Measurement: replay `dream_rsi_jev/feedback.py`'s existing trajectory diagnosis (feature
4, `starved_repairable`/`over_pruning`/`wasted_probes` Nouls in `feedback.md`) before and after on
the same recorded world; pass criterion is a strict decrease in `starved_repairable` count with no
increase in `wasted_probes`. I do not have a run with enough failed, confidently-triaged nodes to
project a percentage honestly; the acceptance test below is the right first measurement.

## Invariants

*Replay exactness*: unaffected — `jev_repairable_p` reads a field recorded once at evaluation time
and revealed unchanged with the `Observation` (`question.py`'s `_reveal`: `metrics=dict(m)`); no
new computation happens during replay. *Prefix-only, deterministic*: unaffected — only reads
already-revealed `obs`, same as every existing helper. *No semantic guidance into the discovery
prompt* (§5.1): unaffected — this never touches `dream_rsi`'s discovery-agent prompt construction;
it is a numeric decision inside the policy's own `solve()`, exactly the class of thing `Observation`
already exposes (scores, deltas, fail_class), not prose fed to a generator. *Fail-open*: unaffected
— missing/absent/under-confident Jev data returns `None` and falls back to the current, unmodified
static rule. *Main-loop semantics*: for plain Dream-RSI (no `jev` key in `metrics`) behaviour is
identical to today; for Jev-enabled runs this is a deliberate, narrowly-scoped correction that only
*completes* wiring `VARIANT-JEV.md` already claims ("overridden when confidence ≥ 0.6"), not a new
semantic direction.

## Implementation sketch

`plugins/dream-rsi/scripts/dream_rsi/observation_signal.py`: add the constant and function (~10
lines) and edit `branch_promising`'s return line (~3 lines changed). No other file changes
required — `_policy_child.py`/`ast_gate.py` already whitelist the whole module, so no sandbox
change is needed. Optionally add one line each to `docs/SPEC.md` S5's helper list and
`skills/dream-rsi/references/policy-api.md`'s import example. No migration: additive, and the
existing `metrics.jev.failure.repairable_p` schema (`enrich.py:52`) is unchanged.

## Acceptance test

Unit test alongside `dream-rsi-jev`'s existing `test_jev_variant.py` pattern (which already
asserts `"repairable_p" in j["failure"]`): build two fake `Observation`s — (a) `fail_class="timeout"`
(in the static set) with `metrics={"jev": {"failure": {"repairable_p": 0.05, "confidence": 0.8}}}`,
and (b) `fail_class="env"` (outside the static set) with `repairable_p=0.95, confidence=0.9`. Pass
criterion: `branch_promising([a], baseline=0.5)` is `False` (would be `True` under current code)
and `branch_promising([b], baseline=0.5)` is `True` (would be `False` under current code); a third
case with `confidence=0.3` (below the 0.6 gate) must reproduce today's static-tuple answer exactly,
proving the fallback path is untouched.

## Risks

Jev's `repairable_p` could be miscalibrated on an unfamiliar domain and override a correct static
classification; bounded by reusing the same 0.6 confidence gate `enrich.py` already applies before
overriding `fail_class`, so this introduces no new tuning surface, only a second consumer of an
existing, already-vetted threshold. If a future policy wants the old behaviour regardless, it can
still call `fc in REPAIRABLE_FAIL_CLASSES` directly, since that tuple remains exported and
untouched.
