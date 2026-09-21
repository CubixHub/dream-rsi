# iter 3 / b01a01

Judge score: 0.981025 · novelty 0.18 · mechanism developer-feedback

## Weakness

`render_developer_prompt` (`dream.py:188-196`) inlines the **entire** `feedback.md` of every prior
version in the cycle, unconditionally:

```python
for m in feedback_versions:                                  # dream.py:192-196
    fb = os.path.join(version_dir(task, t, m), "feedback.md")
    if os.path.isfile(fb):
        with open(fb, "r", encoding="utf-8") as f:
            parts.append(f.read())
```

`feedback_versions` is every prior `m` (`prev = [v["m"] for v in ds["versions"]]`, `dream.py:248`),
and each `feedback.md` (`render_feedback`, `dream.py:31-83`) carries the per-world table, full beta
sweep, a per-round decision trace per world, and the version's complete source under
`## Source of this version`. Measured on this run: `v0/feedback.md` = 7,060 bytes, `v1/feedback.md`
= 14,614 bytes (`dreams/iter_0001/{v0,v1}/feedback.md`); `dream-rsi-jev-demo`'s `v1/feedback.md` =
16,392 bytes. `revisions_m` (`config.py:25`) defaults to 3 and is uncapped, so a `v3` prompt inlines
three such files in full — tens of KB, most of it near-duplicate source/trace text — on top of the
288-line `policy_development.md` template itself. That template already tells the agent how to get
this on demand: `policy_development.md:259` — "Earlier versions … are in `$history_dir/v*/`. Read
their policy code and `score.json`/`beta_sweep.json`." Inlining every earlier version in full spends
the developer agent's attention on redundant text instead of the one thing an incremental revision
actually needs: the immediately-prior version's outcome. No prior attempt (all 12 history proposals
plus this iteration's siblings b00a00, b02a00 — read in full, see Evidence in `proposal.md`) touches
`render_developer_prompt`, `render_feedback`, or `policy_development.md`.

## Mechanism

Only the **last** entry in `feedback_versions` gets its full `feedback.md` inlined; every earlier
version collapses to a one-line digest from its own `score.json`, pointing at the file the template
already tells the agent to read:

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

No new config key required; pure rendering change gated by position in the existing list.

## Expected effect

Targets discovery quality per developer-agent call and its token cost. On the measured `v0`
(7,060 B) / `v1` (14,614 B) pair, a `v2` prompt's feedback block drops from 21,674 B
(old: both in full) to ~14,734 B (new: `v1` in full + one ~120 B digest line for `v0`) — a 32% cut
at depth 2 that widens with `revisions_m`: at depth 5, old sums five full feedbacks (>60 KB); new
stays at one full feedback plus four ~120 B lines. Measure via `len(prompt.encode("utf-8"))` and
`len(prompt.split())` (word-count as a tokenizer-free proxy) for `render_developer_prompt` at each
`m`, before/after, on the same fixtures; correctness via a paired A/B replay (same frozen worlds,
same beta) comparing `V`/`pareto.reward` trend across `m`.

## Invariants

Replay exactness and prefix-only policies: untouched — this only changes prompt text, never what a
replay records or how `solve()` executes. No semantic guidance: the digest reports only measured
facts (`V`, `pareto.reward`, `disqualified`) already shown elsewhere, and literally implements what
`policy_development.md:259` already instructs. Fail-open: missing/malformed `score.json` →
`read_json` returns `{}`, `_fmt` renders `—`, degrading to a bare digest line, never an error.
Main-loop semantics: `prepare_revision`/`accept_revision`/`select` unchanged; only
`render_developer_prompt`'s internals move.

## Implementation sketch

Edit `dream.py:192-196` only (~12-line diff), reusing `_fmt`, `read_json` (imported from `.tree`,
`dream.py:21`), and `version_dir` (`dream.py:26`) already available in the module. No schema,
config, or CLI change; no migration — existing `feedback.md`/`score.json` files are read as-is.

## Acceptance test

New unit test alongside `plugins/dream-rsi/tests/test_dream_select.py`. Fixture: fake
`ds["versions"] = [{"m":0,...},{"m":1,...}]`; write `v0/score.json` (`V=0.80`) and `v0/feedback.md`
(a 7,060-byte string, matching this run's measured `v0`) and `v1/feedback.md` (14,614 bytes, matching
`v1`); call `render_developer_prompt(task, t, 2, [0,1], [])`. Assert, with a fixed byte/token budget
derived from the measured numbers above:
1. `v1`'s full `feedback.md` text appears verbatim (last entry always in full).
2. `v0`'s `## Source of this version` marker and decision-trace lines are absent.
3. The rendered feedback block is **≤ 15,000 bytes** (old scheme: 21,674 bytes) — at least a 30%
   byte reduction — and **≤ 15,000 words** by `len(block.split())` as the token proxy.
4. `v0`'s `V=0.80` still appears in the one-line digest.

Pass criterion: all four hold; test fails loudly if a future change to `render_feedback`'s format
pushes the digest itself over ~300 bytes (guards against the digest regrowing into a second full
block).

## Risks

A developer wanting two non-adjacent versions' full trajectories (e.g. `v3` referencing `v0`
directly) must open `$history_dir/v0/feedback.md` itself — bounded, since the template already
instructs exactly that and the file is always present unmodified. If an agent harness lacked
filesystem read tools for `$history_dir`, this would be a real quality loss; mitigated because the
most recent version — the common case — stays fully inline, and the digest still surfaces the score
trend, so what's lost is trajectory depth, not the trend signal.
