# iter 4 / b01a00

Judge score: 0.986084 · novelty 0.79 · mechanism evaluation

## Weakness

`dream_rsi_jev/screen.py::_novelty` (lines 56-81) is Jev's most expensive feature by a wide margin,
and its cost is structural rather than incidental. Every call builds `prior_proposals` via
`context.py:46-65`, which sorts *all* scored attempt directories lexically and takes the last
`max_prior=12` (`context.py:61`, `dirs[-max_prior:]`) — selected purely by recency, with zero
relevance filtering — each excerpted to `excerpt_chars=1200` (`config.py:20`), for up to 14,400
raw characters of proposal text sent to the judge on every single novelty check. This run's own
`.dream-rsi/log.jsonl` (the "jev_call" cost ledger added by `iter_0002/b02a00`) shows the effect
directly: across 22 real `jev_call` events, `novelty` accounts for 25,497 of 65,049 total input
tokens (39%) from just 4 of 22 calls — an average of 6,374 input tokens/call, 7.8× the `diagnosis`
feature's 812-token average, and well above `judge` (3,553), `speculative` (2,510), and
`candidate_screen` (4,402). Because this run already has 16 scored/screened attempts across three
iterations, `_novelty` is already saturated at the `max_prior=12` cap: this is not a transient
early-run cost that shrinks as things stabilize, it is the *permanent floor* paid on every future
attempt. Worse, cramming 12 full, unfiltered, heterogeneous proposals into one prompt likely
dilutes the judge's attention rather than sharpening it — consistent with observed low-confidence
duplicate calls, e.g. `iter_0003/b01a01`'s `novelty_p=0.18` with `screen_confidence=0.0` despite
being a near-rework of its own parent.

## Mechanism

Replace `_novelty`'s uniform, recency-only prior representation with a two-tier,
information-preserving one. Add a new helper `context.py::prior_digests(task, node_dir, max_prior,
full_detail_n, digest_chars)` that keeps `prior_proposals`'s existing selection (last `max_prior`
scored attempts, unchanged) but represents only the most recent `full_detail_n` (new config key,
default 4) at full `excerpt_chars` text; the remaining `max_prior - full_detail_n` (default 8) are
rendered as one-line digests: `"{id}: [{mechanism}] score={score} — {first digest_chars(200) chars
of proposal}"`. The `mechanism` tag comes from each prior's own already-cached
`eval/jev_novelty.json` (written by this very function at `screen.py:76-77` when that prior was
itself screened) — free, on-disk, no new LLM call. `_novelty` (`screen.py:66-73`) passes this
tiered list as `state["prior_proposals"]` instead of the current uniform list. Two new config keys
join the `novelty` feature block (`config.py:20`): `full_detail_n: 4`, `digest_chars: 200`.

## Expected effect

Cuts `_novelty`'s own prior-proposal payload from 12×1,200=14,400 chars to roughly
4×1,200 + 8×200 = 6,400 chars — a ~55% reduction — while still representing all 12 priors (none
dropped, only compressed), so recall for duplicate detection should not degrade and may improve via
reduced distractor dilution. Measured directly: the existing `log.jsonl` ledger already records
`input_tokens` per `jev_call` with `feature="novelty"`; an A/B run comparing `novelty` token
averages before/after should show the ~50%+ drop, and total run input-token cost (65,049 baseline)
should fall by roughly 0.39 × 0.5 ≈ 18-20% overall, since novelty was 39% of the total. No other
feature's cost, latency, or behavior changes.

## Invariants

Replay exactness and prefix-only determinism are untouched — this only changes what text is sent
to an advisory judge feature, not any recorded observation or policy trace. No semantic guidance is
injected into the discovery prompt (`dream.py`'s developer prompt is untouched by this change).
Fail-open behavior is preserved: if a prior's `jev_novelty.json` is missing (e.g. it predates this
change, or was never screened), `prior_digests` falls back to the current full-excerpt behavior for
that item rather than erroring. Main-loop semantics are unchanged — the `duplicate` decision path,
`duplicate_threshold=0.10`, and `_skip_allowed` budget logic in `screen.py` are all untouched; only
the *content* of one LLM call's `state` changes.

## Implementation sketch

`context.py`: add `prior_digests(task, node_dir, max_prior, full_detail_n, digest_chars) -> list[dict]`
(~25 lines), reusing `prior_proposals`'s directory-selection logic but branching per-item on
recency rank to decide `full` vs `digest` shape; each digest item reads
`read_json(os.path.join(d, "eval", "jev_novelty.json"))` for `mechanism`, falling back to
`{"proposal": read(..., excerpt), "score": s}` (today's shape) when absent. `screen.py::_novelty`
(lines 65, 68): swap the `prior_proposals(...)` call for `prior_digests(...)`, reading
`full_detail_n`/`digest_chars` from `feature(task, "novelty")`. `config.py:20`: add
`"full_detail_n": 4, "digest_chars": 200` to the `novelty` feature dict. No schema change to
`jev_novelty.json` itself (it already carries `mechanism`). ~40 lines net, two files.

## Acceptance test

Unit: with a `node_dir` whose 12 priors include a mix of `jev_novelty.json`-present and absent
items, assert `prior_digests` returns exactly `max_prior` items, the first `full_detail_n` (by
recency) have `len(proposal) <= excerpt_chars` full text, and the rest have digest strings
`<= digest_chars + ~30` chars including the `[mechanism]`/`score=` prefix. A/B: run one iteration
with the change against a snapshot of this run's `iter_0004` state (real API, not mock) and compare
`log.jsonl`'s `novelty`-feature average `input_tokens` before/after; pass if it drops by at least
35% while `novelty_p`/`duplicate` decisions on a held-out set of 3 known-duplicate and 3
known-novel historical proposals (e.g. `iter_0001/b01a01` duplicate at `novelty_p=0.04` vs.
`iter_0001/b02a00` non-duplicate at `novelty_p=0.90`) remain within 0.1 of their original values.

## Risks

A digest could omit the one distinguishing detail between two similar mechanisms among the older 8
priors, weakening detection of a subtle rework; bounded because the 4 most recent priors (where
near-repeats/reworks are statistically most likely, per this run's own duplicate at `b01a01`
immediately following its non-duplicate parent `b01a00`) stay at full detail, and because the
`mechanism` tag itself — already used today by `screen.py`'s own screening — is included in every
digest. If `jev_novelty.json` is corrupt or partially written, the fallback path re-reads the full
excerpt for that item, so the worst case is reverting to today's cost for that one prior, never a
missing or crashing call.
