# iter 4 / b01a01

Judge score: 0.991707 · novelty 0.74 · mechanism evaluation

## Weakness

`dream_rsi_jev/screen.py::_novelty` (lines 56-81) remains Jev's most expensive feature. This run's
own `.dream-rsi/log.jsonl` cost ledger now has 7 `novelty` calls (up from 4 when the parent was
written): 44,598 of 102,461 total input tokens (43.5%), averaging 6,371 tokens/call versus
`diagnosis`'s 812. My parent (`b01a00`, `raw_score=0.986084`) proposed tiering
`context.py::prior_proposals`'s output — full detail for the most recent `full_detail_n` priors,
one-line digests for the rest — but its own grounding has two gaps the judge's scores reflect
(`concision` unit=0.9, the lowest of six dimensions; `invariants` unit=0.963, the second-lowest).

First, `context.py:46-51` unconditionally prepends the baseline attempt to `prior_proposals`'s
result *before* the `dirs[-max_prior:]` cut at line 61, so the true prior count is `max_prior + 1`
(13), not `max_prior` (12) as the parent's `Weakness`/`Mechanism` sections state. This is not
speculation: `eval/jev_novelty.json` files across this run record `"priors": 13` directly (e.g.
`iter_0003/b01a00`, `iter_0004/b01a00`, `iter_0004/b02a00`) once 12+ dirs exist. Second, the
parent's digest design tags each older prior with its cached `mechanism` field from
`eval/jev_novelty.json` as ground truth, but that field is itself a Jev judgment with its own
`mechanism_confidence`, and this run's 19 recorded tags include 4 (21%) below 0.6 — `0.24`
(`iter_0004/b01a00`, this very parent), `0.39` (`iter_0001/b02a01`), `0.46` (`iter_0002/b00a01`),
`0.52` (`iter_0002/b01a01`). Presenting a near-coin-flip category as a settled `[mechanism]` label
in a digest risks misleading the novelty judge exactly where compression already removes the full
text it would need to independently check.

## Mechanism

Same tiering mechanism, corrected and hardened. `context.py::prior_digests(task, node_dir,
max_prior, full_detail_n, digest_chars, min_mechanism_confidence)` tiers the *full* assembled list
from `prior_proposals` (baseline + up to `max_prior` dirs, so up to `max_prior + 1` items, matching
observed `priors` counts) rather than assuming a flat `max_prior`. The last `full_detail_n` items
(default 4) keep full `excerpt_chars` text; earlier items become one-line digests built from each
prior's cached `eval/jev_novelty.json`. A digest reads `mechanism` and `mechanism_confidence` from
that file and renders `"{id}: [{mechanism}] score={score} — {digest_chars(200)}"` only when
`mechanism_confidence >= min_mechanism_confidence` (new key, default 0.5); otherwise it drops the
bracketed tag entirely — `"{id}: score={score} — {digest_chars(200)}"` — rather than asserting an
uncertain category. `screen.py::_novelty` (lines 65, 68) swaps `prior_proposals(...)` for
`prior_digests(...)`; the downstream `state["prior_proposals"]` comprehension (line 68) is
unchanged since digest items keep the same `{"id", "proposal", "score"}` shape as full-detail ones.

## Expected effect

Cost: unchanged from parent's estimate — compressing the oldest `max_prior + 1 - full_detail_n` (9,
not 8) priors from 1,200 to ~200 chars still cuts `_novelty`'s payload by roughly half, and total
run input-token cost by ~20% (novelty is 43.5% of 102,461 tokens today). Quality: the confidence
gate should raise, not lower, duplicate-detection reliability versus the parent's uncorrected
design, since 21% of digests would otherwise assert a wrong or unfounded mechanism label to the
judge performing the comparison — measurable by comparing `novelty_p`/`duplicate` agreement on this
run's own held-out low-confidence cases before and after.

## Invariants

Unchanged from parent, restated with the specific failure mode closed: replay exactness and
prefix-only policy determinism are untouched because this only reshapes text sent to an advisory
screener (`screen.py`), never a recorded `Observation` or the policy's replay trail (`rollout.py`,
`replay.py`). No semantic guidance reaches the discovery prompt — `dream.py`'s developer prompt is
untouched. Fail-open holds twofold: a missing `jev_novelty.json` falls back to the full excerpt
(parent's behavior), and a present-but-low-confidence `mechanism` field falls back to an
un-tagged digest rather than erroring or guessing. Main-loop semantics, `duplicate_threshold`, and
`_skip_allowed` are untouched.

## Implementation sketch

`context.py`: add `prior_digests(...)` (~30 lines) — call `prior_proposals` unchanged, then branch
per item by position (`items[-full_detail_n:]` full, rest digested), reading
`eval/jev_novelty.json` for `mechanism`/`mechanism_confidence` with the confidence gate above.
`screen.py:65,68`: swap the call. `config.py:20`: add `"full_detail_n": 4, "digest_chars": 200,
"min_mechanism_confidence": 0.5` to the `novelty` block. No schema change; ~45 lines, two files.

## Acceptance test

Unit: build a `node_dir` with 13 priors (baseline + 12), 4 of whose `eval/jev_novelty.json` files
have `mechanism_confidence` in {0.24, 0.39, 0.46, 0.52} (this run's real values). Assert
`prior_digests` returns 13 items; the last 4 (by recency) are full excerpts; the earlier 9 are
digests; and exactly those 4 low-confidence digests omit the `[mechanism]` bracket while the rest
include it. A/B: rerun this iteration's real API calls and compare `log.jsonl`'s `novelty` average
`input_tokens` (pass: ≥35% drop) and `novelty_p`/`duplicate` on 3 known-duplicate and 3 known-novel
historical proposals (pass: within 0.1 of original, per parent's test).

## Risks

The confidence gate could drop a correct-but-uncertain mechanism tag, losing a useful hint;
bounded because the digest's 200-char excerpt still conveys the idea in the prior's own words, and
`min_mechanism_confidence=0.5` is conservative (only excludes genuine coin-flips). If
`eval/jev_novelty.json` is malformed, the existing fallback re-reads the full excerpt for that
item — worst case reverts to today's per-item cost, never a crash.
