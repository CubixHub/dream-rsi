# iter 3 / b01a00

Judge score: 0.97588 · novelty 0.93 · mechanism developer-feedback

## Weakness

`render_developer_prompt` (`plugins/dream-rsi/scripts/dream_rsi/dream.py:188-215`) builds the
policy-development prompt by concatenating the **entire** `feedback.md` of every prior version in
the current dream cycle, unconditionally:

```python
for m in feedback_versions:                                  # dream.py:192-196
    fb = os.path.join(version_dir(task, t, m), "feedback.md")
    if os.path.isfile(fb):
        with open(fb, "r", encoding="utf-8") as f:
            parts.append(f.read())
```

`feedback_versions` is `prev = [v["m"] for v in ds["versions"]]` (`dream.py:248`) — *every* earlier
`m`, not just the last one — and `render_feedback` (`dream.py:140-185`) embeds, per version: the
per-world outcome table, the full beta sweep, a **per-round decision trace for every world**
(`## Decision trace per world`, one line per round per world), and the version's **complete source
code** (`## Source of this version`). Measured on this very run:
`/Users/danrodd/dream-rsi-self/.dream-rsi/dreams/iter_0001/v0/feedback.md` is 7,060 bytes and
`v1/feedback.md` is 14,614 bytes; `/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/dreams/iter_0001/v1/feedback.md`
is 16,392 bytes. At the default `revisions_m=3` (`config.py:25`), the prompt for `v3` inlines three
of these in full — 25-40KB of mostly-redundant text on top of the ~16KB `policy_development.md`
template itself (288 lines) — and nothing caps `revisions_m`, so the growth is linear in cycle
depth with no ceiling. Worse, this duplicates information the very same template already tells the
agent how to fetch on demand: `policy_development.md:259` says "Earlier versions of this dreaming
round are in `$history_dir/v*/`. Read their policy code and `score.json`/`beta_sweep.json`" — the
agent has file access to `version_dir(task, t, m)` for every prior `m`. Inlining full source and
full per-round traces for versions other than the immediately-preceding one adds no information
the agent cannot already pull itself, while diluting the developer agent's attention on the one
thing that actually matters for an incremental revision: the latest version's outcome and the
concrete diff needed. This is a discovery-quality-per-call problem distinct from anything the six
already-implemented fixes touch (cold-start margin, `branch_failed_hard`, judge confidence
weighting, diagnosis `min_rounds`, the Jev call ledger, `harness_fail_class` provenance) and from
the four still-deferred ideas (tie retest, `branch_promising` repairability, noul confidence,
worker retry) — none of which touch prompt construction at all.

## Mechanism

In `render_developer_prompt`, change the loop over `feedback_versions` so only the **most recent**
entry gets its full `feedback.md` inlined; every earlier version contributes a one-line digest
built from its already-written `score.json`, plus an explicit pointer to the files the template
already invites the agent to read:

```python
for i, m in enumerate(feedback_versions):
    vdir = version_dir(task, t, m)
    if i == len(feedback_versions) - 1:
        fb = os.path.join(vdir, "feedback.md")
        if os.path.isfile(fb):
            with open(fb, "r", encoding="utf-8") as f:
                parts.append(f.read())
    else:
        sc = read_json(os.path.join(vdir, "score.json")) or {}
        p = sc.get("pareto") or {}
        parts.append(f"- v{m} ({sc.get('label','')}): V={_fmt(sc.get('V'))} "
                      f"pareto.reward={_fmt(p.get('reward'))} "
                      f"disqualified={sc.get('disqualified') or 'no'} "
                      f"— full trajectory/source at `$history_dir/v{m}/`")
```

No new config key is needed; this is a pure rendering change, gated only by position in the
existing list. (An optional `dream.feedback_full_versions` int, default `1`, could let the harness
keep more than one full feedback verbatim, but the mechanism works with the hardcoded default.)

## Expected effect

Targets discovery quality per developer-agent call and its cost. Quality: with full detail
available for only the immediately-preceding version, the developer's limited attention is spent on
the one comparison that actually drives an incremental edit, instead of being spread across
`revisions_m` near-duplicate blocks of source code and round-by-round traces it was never going to
diff by hand. Cost: on the measured `v0`/`v1` pair above, preparing `v2` would drop from
7,060+14,614=21,674 bytes of feedback to ~14,614+150≈14,764 bytes (a ~32% cut at depth 2); at
`revisions_m=5` the old scheme sums five full feedbacks (worst case >60KB) while the new one stays
near one full feedback plus four ~150-byte lines — savings that grow with cycle depth instead of
shrinking. Measure by diffing `len(prompt)` (or a token count) for `prepare_revision` at each `m`
before/after, and by comparing `V`/`pareto.reward` trend across `m` within a cycle on a fixed set of
frozen worlds (paired A/B, same worlds, same beta, only this prompt change flipped).

## Invariants

Replay exactness: untouched — this only changes what text goes into the developer's *prompt file*,
never what gets recorded from a replay or when. Prefix-only policies: untouched — `solve()`'s prefix
contract is unaffected; this is upstream of policy execution entirely. No semantic guidance: this
adds no strategy hints, thresholds, or evaluative language — it summarizes existing measured facts
(`V`, `pareto.reward`, `disqualified`) that were already being shown, just less redundantly, and it
literally implements what `policy_development.md:259` already tells the agent to do (read
`$history_dir/v*/` itself). Fail-open: if `score.json` is missing or malformed, `read_json` returns
`{}` / `_fmt` renders `—`, degrading gracefully to a bare "v{m}: — " line rather than erroring.
Main-loop semantics: `prepare_revision`, `accept_revision`, and `select` are unchanged; only
`render_developer_prompt`'s internals move.

## Implementation sketch

Edit `dream.py:191-196` only (~12 line diff), reusing `_fmt`, `read_json`, and `version_dir`
already imported/defined in the module. No schema, config, or CLI change; no migration — existing
`feedback.md`/`score.json` files are read as-is, the change only affects future prompt renders.
Estimated size: <20 changed lines.

## Acceptance test

Unit test in the existing dream-phase test area: construct a fake `ds["versions"]` with 3 entries,
write minimal `score.json`+`feedback.md` fixtures for `v0..v2` with distinguishable byte lengths,
call `render_developer_prompt(task, t, 3, [0,1,2], [])`, and assert (a) the rendered prompt contains
`v2`'s full `feedback.md` text verbatim, (b) it does **not** contain `v0`'s or `v1`'s
`## Source of this version` marker, and (c) `len(prompt)` is strictly less than the old
concatenate-everything render on the same fixtures. Pass criterion: all three hold and the fixture
`v2`'s per-world numbers still round-trip into the visible line for `v0`/`v1`.

## Risks

If a developer genuinely needs to compare two non-adjacent versions' full trajectories (e.g. `v1`
regressed and `v3` wants to reference `v0`'s reasoning specifically), it must now open
`$history_dir/v0/feedback.md` itself rather than have it pushed inline — bounded by the template
already telling it to do exactly that, and by the file always being present. If an agent harness
lacks filesystem read tools for `$history_dir`, this would be a real quality loss; mitigated by
keeping the *most recent* version always in full (the common case that matters most) and by the
one-liner still surfacing the score trend, so the loss is depth of detail, not the trend signal
itself.
