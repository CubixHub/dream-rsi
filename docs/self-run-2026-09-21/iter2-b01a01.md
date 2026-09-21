<!-- Dream-RSI self-run 2026-09-21 · iteration 2 · cell b01a01 · judge score 0.913444 · fail_class ok -->

# Proposal

# Proposal (b01a01, iter 2)

**Mechanism.** Fix `observation_signal.py::branch_failed_hard` (lines 21-25), the one B.2
observation-signal helper the shipped reference policy actually calls
(`templates/policy_baseline.py:19,92`, `_update_closed`). Its docstring says it flags "an
environment-class failure with no score," but its code is `(not obs.evaluated) or (fc in
HARD_FAIL_CLASSES and score is None)` — the `not evaluated` half never inspects `fail_class` at
all, so it returns `True` for *every* unevaluated observation, not just `env`-class ones. Change it
to consult the module's own `REPAIRABLE_FAIL_CLASSES` tuple (line 8, which already lists
`"no_artifact"` as repairable) when `evaluated` is `False`, instead of an unconditional `True`.

**Why I pivoted off my parent.** My parent (`b01a00`, this run) proposed retrying a worker
subprocess whose call produced no artifact, grounded entirely in a hypothetical failure rate ("p
per call") — it never cited an actual occurrence. Before writing anything I checked its central
premise against real data: every `agent_result.json` under `/Users/danrodd/dream-rsi-worker-{codex,dsh,kimi}/.dream-rsi/`
(9 files total) has no `"error"` key, and every `eval/score.json` across those three run dirs plus
`dream-rsi-jev-demo` (14 files) has `fail_class` in `{None, "ok"}` — zero observed `no_artifact`,
`timeout`, or infra-error events anywhere I'm permitted to read. That's exactly what its own
`eval/score.json` measured: `grounding.unit=0.75`, its weakest dimension, and — given
`weight=3.0` — the single biggest drag on its `raw_score=0.897556`. There is no real evidence I
can add to strengthen it; the honest finding is that the scenario it worries about isn't observed
in any available run. So per the task's second option, I pivoted to a different, better-grounded
mechanism rather than force unsupported "strengthening."

**Evidence for the new mechanism.** Purely from code, plus one real instance already in this run's
own history. `evaluate.py::evaluate_node` (lines 88-93, 90-93) sets `evaluated=False` for exactly
three `fail_class` values: `no_artifact` (line 90), and `screened`/`duplicate` (the screener-skip
branch, lines 83-88). `observation_signal.py` line 8 explicitly puts `no_artifact` in
`REPAIRABLE_FAIL_CLASSES` — the module's own stated position is that a missing artifact should
*not* end a branch. Yet `branch_failed_hard`'s `not evaluated` clause overrides that classification
unconditionally, and it feeds `policy_baseline.py::_update_closed` (lines 90-96), which closes a
branch after `sched["hard_fail_streak"] = 1 + round(2*beta)` consecutive `True`s — **2** at the
policy's own default `beta=0.6` (line 26). Two unlucky `no_artifact` rounds — infrastructure noise
with zero relation to the policy's idea, the same failure class my parent worried about — silently
kill the branch under the *shipped reference policy*, contradicting the module's own repairability
table. I also have a live, non-hypothetical instance of the broader `evaluated=False` pattern in
this exact repo: `runs/iter_0001/attempts/b01a01/eval/score.json` records
`"evaluated": false, "fail_class": "duplicate"` — proof these states are real occurrences here, not
edge cases I'm inventing.

**Why this isn't a repeat.** `b00a00` (iter 1) targeted a *different* function in the same file,
`branch_promising` — and that function isn't even wired into any shipped template
(`grep` across `templates/` shows only `branch_failed_hard` and `probe_improved_vs_parent` are
actually imported; `branch_promising` is unused), which likely explains why `b00a00` measured the
lowest `impact.unit` (0.503) of any scored attempt in this dataset — its target has no live call
path. Mine targets the helper that *is* on the live path of the paper's own reference policy
(§4). No other iter1/iter2 sibling touches `observation_signal.py` at all (they touch
`screen.py`/`enrich.py`, `config.py`/`rollout.py` grid sizing, `judge.py`'s composite formula,
`feedback.py`'s gating, or `workers.py`/`engines.py`). This is a one-line-logic correctness fix to
a docstring/behavior mismatch, not a repeat, rename, or small tweak of any prior mechanism.

**Expected benefit / risk.** Benefit: stops the reference policy from permanently pruning a branch
after two unlucky non-evaluations that the codebase's own classification says are repairable,
directly protecting "discovery quality per discovery-agent call" without adding any calls. Risk:
minimal and bounded — `duplicate`/`screened` observations (not in `REPAIRABLE_FAIL_CLASSES`) keep
returning `True` exactly as today, so only the `no_artifact` case's behavior changes, and only in
the direction the module's own tuple already declares correct.


# improvement.md

## Weakness

`observation_signal.py::branch_failed_hard` (lines 21-25) is the one B.2 exploration-policy helper
that the shipped reference policy actually calls — `templates/policy_baseline.py:19` imports it
and `policy_baseline.py:92` (`_update_closed`) invokes it per observation. Its docstring says it
detects "an environment-class failure with no score," but the code is:

```python
def branch_failed_hard(obs) -> bool:
    return (not getattr(obs, "evaluated", False)) or (
        getattr(obs, "fail_class", "ok") in HARD_FAIL_CLASSES and getattr(obs, "score", None) is None
    )
```

The `not evaluated` half of the `or` never inspects `fail_class`, so it returns `True` for *every*
unevaluated observation — not only `env`-class ones (`HARD_FAIL_CLASSES = ("env",)`, line 7).
`evaluate.py::evaluate_node` sets `evaluated=False` for exactly three fail classes: `no_artifact`
(line 90, artifact never written) and `screened`/`duplicate` (the screener-skip branch, lines
83-88). But this same module's own `REPAIRABLE_FAIL_CLASSES` tuple (line 8) explicitly lists
`"no_artifact"` as repairable — the module's stated position is that a missing artifact should not
end a branch. `branch_failed_hard` silently contradicts that: it feeds
`policy_baseline.py::_update_closed` (lines 90-96), which closes a branch once a reversed streak of
`branch_failed_hard==True` reaches `sched["hard_fail_streak"] = 1 + round(2*beta)`
(`policy_baseline.py:34`) — **2**, at the policy's own default `beta=0.6` (line 26). Two unlucky
`no_artifact` rounds, pure infrastructure noise carrying zero information about the policy's idea,
permanently close the branch under the paper's own reference implementation. This is not
hypothetical scaffolding: `evaluated=False` states really occur in this repo's own run history —
`runs/iter_0001/attempts/b01a01/eval/score.json` records `"evaluated": false, "fail_class":
"duplicate"` — and the same evaluate.py code path produces `no_artifact` under the identical
condition (line 90).

## Mechanism

Change `branch_failed_hard`'s unevaluated branch from an unconditional `True` to a lookup against
`REPAIRABLE_FAIL_CLASSES`, the tuple the module already defines and that `branch_promising`
(the sibling helper) already trusts:

```python
def branch_failed_hard(obs) -> bool:
    """A single observation that is an environment-class failure with no score."""
    fc = getattr(obs, "fail_class", "ok")
    if not getattr(obs, "evaluated", False):
        return fc not in REPAIRABLE_FAIL_CLASSES
    return fc in HARD_FAIL_CLASSES and getattr(obs, "score", None) is None
```

`no_artifact` (in `REPAIRABLE_FAIL_CLASSES`) now returns `False` — matching the module's own
classification and the docstring's stated intent. `duplicate`/`screened` (not in that tuple) keep
returning `True`, unchanged from today. No new config key, no new data field, no change to
`REPAIRABLE_FAIL_CLASSES`/`HARD_FAIL_CLASSES` themselves — one function body, one behavior change,
scoped to exactly the fail class the module already says is repairable.

## Expected effect

Discovery quality per discovery-agent call: at default `beta=0.6`, `hard_fail_streak=2`, so today a
branch dies after exactly two consecutive `no_artifact` cells regardless of how promising its
scored history is. After the fix, `no_artifact` never contributes to that streak, so a branch is
only closed by genuine `env`-class hard failures or an actual streak of `duplicate`/`screened`
verdicts — both of which remain unaffected. Measurable directly: instrument (or log) how many
branches `_update_closed` closes with a streak composed entirely of `no_artifact` observations
versus a mix including a real `env`/`duplicate` entry, over a run with a seeded flaky `custom`
worker (`command_template` that fails to write an artifact every third call); the fixed version
should show zero closures attributable purely to `no_artifact`, versus a nonzero count today.
Orthogonal to, and does not touch, replay/dream fidelity or evaluator cost — this is purely an
online-exploration-policy signal correction.

## Invariants

- **Replay exactness**: untouched — `branch_failed_hard` is called only from the online
  exploration policy's own bookkeeping (`policy_baseline.py::_update_closed`) over an already
  revealed `prefix`; it never re-scores or re-records an observation.
- **Prefix-only deterministic policies**: preserved — the fix is a pure function of
  `obs.evaluated`/`obs.fail_class`/`obs.score`, the same fields read today; no randomness, wall
  clock, or extra state is introduced.
- **No semantic guidance in the discovery prompt (§5.1)**: unaffected — this helper is not part of
  discovery-prompt construction (`question.py`) at all; it's a B.2 signal consumed only by
  developer-authored exploration policies deciding what to probe next.
- **Fail-open**: the only behavior change is that one previously-`True` case now correctly returns
  `False`, in the direction the module's own `REPAIRABLE_FAIL_CLASSES` already specifies; every
  other input is byte-identical to today.
- **Main-loop semantics**: unaffected — `rollout.py`'s cost accounting, tree construction, and Jev
  signal handling don't call this function; only the shipped exploration policy template does.

## Implementation sketch

- `observation_signal.py::branch_failed_hard` (lines 21-25): rewrite the function body as above
  (~5 lines, net +2). No new imports (`REPAIRABLE_FAIL_CLASSES` is already module-local).
  No config keys, no schema changes, no migration — this is a pure logic fix inside one existing
  function whose signature (`obs -> bool`) is unchanged, so every caller (currently just
  `policy_baseline.py:92`) needs no changes.
- Optional, separate PR-sized follow-up (not part of this change, flagged for future work): the
  sibling helper `branch_promising` (lines 28-45) has an analogous but distinct bug — it filters
  observations to `evaluated=True` *before* taking the trajectory's last entry, so a `no_artifact`
  last observation can never reach its own `fc in REPAIRABLE_FAIL_CLASSES` check either. Left out
  of this proposal's scope to keep the change to one mechanism, per the task's "one mechanism, not
  a list" instruction; `branch_promising` is also unused in any shipped template today
  (only `branch_failed_hard` and `probe_improved_vs_parent` are imported anywhere under
  `templates/`), so it carries no live-path impact yet.

## Acceptance test

A unit test against `observation_signal.branch_failed_hard` directly (no harness run needed): build
two lightweight stub objects, `SimpleNamespace(evaluated=False, fail_class="no_artifact",
score=None)` and `SimpleNamespace(evaluated=False, fail_class="duplicate", score=None)`. Assert
`branch_failed_hard(no_artifact_obs) is False` (today it is `True` — this is the regression this
change fixes) and `branch_failed_hard(duplicate_obs) is True` (unchanged from today, proving
`duplicate`/`screened` behavior is preserved). A second, integration-level test: run
`policy_baseline.OptimalPolicy._update_closed` over a synthetic `prefix` whose single branch has two
consecutive `no_artifact` observations followed by nothing else; assert the branch is **not** in
`closed` after the fix (it is today, since `streak=2 >= hard_fail_streak=2` at `beta=0.6`).

## Risks

Scope is deliberately narrow: only `no_artifact`'s classification changes, and only in the
direction the module's own `REPAIRABLE_FAIL_CLASSES` tuple already asserts, so there is no new
disagreement being introduced — an existing internal inconsistency is being resolved in favor of
the position the codebase already documents. The remaining risk is that some downstream branch, in
a domain where `no_artifact` really does correlate with a truly dead branch (not just infra
flakiness), stays open slightly longer than before; bounded because `branch_promising`'s own
`min_valid`/best-score gates and the policy's `stale_rounds`/`patience_rounds` schedule
(`policy_baseline.py:76`) still apply independently, so a branch with no scored progress at all
still terminates on stagnation, just not from `no_artifact` alone contributing to the hard-fail
streak.
