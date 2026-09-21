# iter 3 / b02a00

Judge score: 0.871228 · novelty 0.92 · mechanism bugfix

## Weakness

`dream_rsi_jev/feedback.py::_trajectory_state` (line 28) builds the per-cell state that feature 4
("replay-trajectory diagnosis") sends to the Jev API for the `starved_repairable` question ("Did a
branch whose last result was a repairable failure with a good earlier score never get another
attempt?", `DIAGNOSES` dict, line 16):

```python
"repairable_p": ((n.get("metrics") or {}).get("jev") or {}).get("repairable_p")
```

This key does not exist at that path. `enrich.py::failure_triage` (lines 50-54) writes
`repairable_p` one level deeper, nested under `"failure"`:
`out["metrics"]["jev"]["failure"]["repairable_p"] = rep`, alongside `fail_class`, `confidence`,
`harness_fail_class`. `enrich()` (line 89) merges the whole triage result as one sub-dict —
`out["metrics"]["jev"] = {**out["metrics"].get("jev", {}), **tri["metrics"]["jev"]}` where
`tri["metrics"]["jev"] == {"failure": {...}}` — so it is never flattened to the top level. The
shipped test `test_jev_variant.py::test_failure_triage_on_failed_attempt` (lines 142-156)
documents the real path directly: `self.assertIn("repairable_p", j["failure"])`. Consequently
every cell's `repairable_p` sent to the diagnosis call is `None`, unconditionally, on every world,
in every run — one of feature 4's five diagnosis dimensions is structurally blind to the exact
signal its own question was written to use. I confirmed the field is live in production requests
(not dead code) by decoding a real cache entry,
`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/jev-cache/9c1e67058948e8e62166e666.json`: its
`request.state` carries `"repairable_p": null` per revealed cell in the exact shape
`_trajectory_state` emits — null there is *correct* (both cells are `fail_class: "ok"`, never
triaged), but it proves the key name and shape the diagnosis call actually receives. No evidence
run currently contains a genuine triaged failure (iteration-2 `b02a01` made the same observation
for a sibling field), so the defect's effect hasn't shown up in a rendered `feedback.md` yet — but
the bug is unconditional in the code and will fire the moment a Jev-enabled run diagnoses a world
containing one.

## Mechanism

One-line fix in `_trajectory_state`: read the field where it is actually written, falling back to
the (currently unused) flat key for forward compatibility if a future producer ever writes it
there directly:

```python
j = (n.get("metrics") or {}).get("jev") or {}
"repairable_p": (j.get("failure") or {}).get("repairable_p", j.get("repairable_p"))
```

No config keys, no new files, no change to `enrich.py`, `client.py`, or the `DIAGNOSES` question
set — only the read path that assembles diagnosis state.

## Expected effect

This restores the intended signal to feature 4's `starved_repairable` dimension, one of the five
categories rendered into every `feedback.md` the policy-development agent reads before writing the
next version (`dream.py::render_developer_prompt`, line 188, which inlines each version's
`feedback.md`). Today that dimension's Jev judgment is made with a structurally missing input on
every call; after the fix it sees the real per-cell repairability probability the enricher already
computed, at zero added Jev calls or latency (same single `client.ask` per world, same five
questions — only the `state` dict passed in gets one previously-null field populated on triaged
failures). Effect on "discovery quality per discovery-agent call": more accurate
`starved_repairable` p-values should more often steer the developer agent toward adding a
repairable-failure recovery slot when warranted and away from it when not, rather than a p-value
computed with the signal masked. Measurable via: (a) the acceptance-test unit check below,
directly verifying non-null propagation; (b) an A/B replay — construct two policy-development
cycles over an identical seeded world containing a deliberately repairable failure, one with the
patched `_trajectory_state` and one without, and diff the `starved_repairable` probability in the
resulting `jev-cache` request/response pair.

## Invariants

- **Replay exactness** (observations recorded once): untouched — `_trajectory_state` runs after
  `replay_world` has already finished and written `score.json`/`replay/*.json`; it only reads
  already-recorded `tree.json` node metrics for rendering, never re-observes or mutates a node.
- **Prefix-only deterministic policies**: untouched — feedback rendering is strictly post-replay,
  outside the policy's decision path.
- **No semantic guidance injected into the discovery prompt** (§5.1): untouched — this only fixes
  what data reaches an *already-existing* Jev diagnosis question in the *developer*-facing
  feedback loop (feature 4), not the discovery-agent's exploration prompt; no new signal or
  guidance category is introduced, only a pre-existing one is unbroken.
- **Fail-open**: untouched — the diagnosis call is already wrapped in `try/except JevError` in
  `feedback()` (lines 53-57); this change only alters the `state` dict built before that call.
- **Main-loop semantics unchanged**: no config, no decision rule, no gating logic changes — purely
  a data-plumbing correction to an existing evaluator instrumentation feature.

## Implementation sketch

- `plugins/dream-rsi-jev/scripts/dream_rsi_jev/feedback.py`, function `_trajectory_state` (lines
  20-33): replace the one dict-lookup line as shown above. ~2 lines changed.
- No migration needed: cached `jev-cache/*.json` entries key on the full request body including
  `state`, so once a node's `repairable_p` is genuinely non-null the cache key naturally differs
  from any stale (all-null) prior request — no explicit invalidation required.

## Acceptance test

Add `test_diagnosis_state_includes_repairable_p` to `test_jev_variant.py` (same file/class as
`test_triage_provenance_field`, which already demonstrates the fixture pattern): run `step`, write
a `solution.py` that raises a `RuntimeError`, evaluate the node (as `test_failure_triage_on_failed_attempt`
does) so `metrics.jev.failure.repairable_p` is populated in `tree.json`, then call
`feedback._trajectory_state` directly on a hand-built `world_json`/`tree` pair referencing that
node and assert `rounds[0]["revealed"][0]["repairable_p"] is not None` and equals the value stored
in `eval/score.json`. Pass criterion: assertion holds post-fix; fails (asserts `None`) against the
current code, demonstrating the regression the fix closes.

## Risks

Minimal: a purely additive read of an already-recorded field, with a safe two-level fallback so no
prior behavior for `"ok"` (untriaged) nodes changes — `repairable_p` stays `None` there exactly as
today. No control flow, cost, latency, or config surface changes. The only failure mode is if some
future code path writes `repairable_p` at a third, still-different location, in which case the
diagnosis question reverts to today's always-null behavior for that path only — never worse than
the status quo.
