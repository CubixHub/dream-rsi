# iter 3 / b00a00

Judge score: 0.963659 · novelty 0.79 · mechanism evaluation

## Weakness

`replay.py::replay_world` computes `pressure_rounds = sum(1 for t in trail if int(t.get("legal_before",
0)) > int(t.get("workers", workers)))` and `had_selection_pressure = pressure_rounds > 0`
(replay.py:31-36). This only detects *branching* contention: a round where the legal frontier
exceeded worker slots. `dream.py::select()` (lines 368-378) uses exactly this field to decide
`contention["worlds_with_selection_pressure"]` and `evidence_free_tie`. It cannot see two other
choice-bearing behaviors the trail already records: submitting a smaller batch than the policy was
entitled to (width), or stopping voluntarily while legal actions remained (stop).

This is not hypothetical — it is this run's own fresh iteration-2 evidence.
`.dream-rsi/dreams/iter_0002/v0/score.json` shows the incumbent v0 revealing 6/6 cells in both
worlds, V=0.937278. `.dream-rsi/dreams/iter_0002/v1/score.json` shows the developer's v1 revealing
only 4/6 cells in both worlds — round 2's batch is the single cell `["b02a01"]`,
`stop_reason: "empty_batch"` — yet reaching the *identical* best score as v0 in both worlds
(0.983667 and 0.980889 respectively) and winning selection
(`selection.json`: `"note": "selected v1 in place of the incumbent v0: beats V^0=0.9373 by
+0.0150"`). `scoring.py::replay_score`, `V = attainment − β1·N + β2·N/k` (line 24-26), mechanically
rewards the smaller `N`: v1 found the same best score with fewer probes, a genuine, informative
stopping judgment. Yet `dreams/iter_0002/v1/score.json`'s `per_world` records
`"had_selection_pressure": false, "pressure_rounds": 0` for both worlds, because `legal_before`
(3) never exceeded `workers` (3) at any round — the exact behavior that won this cycle is invisible
to the diagnostic meant to certify that a selection was evidence-based.

## Mechanism

Extend `replay_world` to compute two additional signals from the same `trail`/`stop_reason` data
already captured, with no new replay calls: `width_pressure_rounds = sum(1 for t in trail if
len(t.get("batch", [])) < min(int(t.get("legal_before", 0)), int(t.get("workers", workers))))` —
a round where the policy had room and legal candidates for a bigger batch but chose fewer — and
`had_stop_pressure = bool(trail) and result.get("stop_reason") == "empty_batch" and
int(trail[-1].get("legal_before", 0)) > 0` — the world ended because the policy submitted an empty
batch while actions were still legal, as opposed to `all_revealed`/`max_rounds` (forced stops with
no choice). Add `had_width_pressure = width_pressure_rounds > 0` and a combined
`had_choice_pressure = had_selection_pressure or had_width_pressure or had_stop_pressure`.
`had_selection_pressure`/`pressure_rounds` stay byte-identical. Thread the three new keys through
`dream.py::evaluate_version`'s `pw` dict (next to the existing two, dream.py:70-73) and the
feedback.md per-world table row (dream.py:150-158). In `select()` (dream.py:368-378), switch
`n_pressure` to count `had_choice_pressure` instead of `had_selection_pressure`, and add
`contention["pressure_breakdown"] = {"branch": n_branch, "width": n_width, "stop": n_stop}` so a
developer can see which kind of judgment, if any, a tie or win rested on.

## Expected effect

Purely additive measurement: no change to `V`, `winner_m`, or any agent/evaluator call count, so
discovery-agent-call cost and evaluator latency are unaffected — zero added cost. It improves
evaluator fidelity for the "was this selection evidence-based" diagnostic the parent mechanism
introduced: in this run's own 4 evaluated per-world results (v0×2, v1×2), branch pressure is 0/4,
but v1's 2/2 worlds demonstrably exercised width/stop choice; under the new signal those 2/2
correctly register `had_choice_pressure=True` where today `had_selection_pressure` reports `False`
for all 4. Measured by re-running the new function over already-captured trail files (no new
evaluator calls) — see Acceptance test.

## Invariants

- **Replay exactness**: no change to `_probe_replay`, `probe_batch`, or `Observation` recording;
  reads only already-recorded `trail`/`stop_reason` fields, post-hoc, once per replay.
- **Prefix-only deterministic policies**: `policy_runner.py`/`_policy_child.py` execution is
  untouched.
- **No semantic guidance in the discovery prompt**: this never runs during the online/discovery
  phase. It is a dream-phase replay diagnostic, written to `feedback.md`/`selection.json` — the
  same developer-facing channel `had_selection_pressure` already uses for the next dream cycle's
  developer agent, so no new information channel is introduced.
- **Fail-open**: if `trail` is empty or entries lack `batch`/`legal_before`, all new fields default
  to `False`/`0`, and `had_choice_pressure` degrades to today's `had_selection_pressure` value.
- **Main-loop semantics unchanged**: `select()`'s winner computation (`best_val`, `winner_m`,
  writing `task.policy_file()`) is untouched; only the auxiliary `contention` diagnostic and its
  note text change — the same scope of change as the parent mechanism this extends.

## Implementation sketch

- `replay.py::replay_world` (~12 lines): add `width_pressure_rounds`/`had_width_pressure`/
  `had_stop_pressure`/`had_choice_pressure` computation after the existing `pressure_rounds` line;
  add the four keys to the returned dict.
- `dream.py::evaluate_version` (~4 lines): copy the new keys into `pw`.
- `dream.py::select()` (~8 lines): switch `n_pressure` to `had_choice_pressure`; add
  `pressure_breakdown` with branch/width/stop counts.
- `dream.py` feedback.md table renderer (~3 lines): show which kind of pressure applied when
  `had_selection_pressure` is `False` but `had_choice_pressure` is `True`.
- No config keys, no migration: existing `per_world`/`selection.json` files simply lack the new
  keys; every reader already uses `.get(...)`. Estimated total: ~30 lines across two files.

## Acceptance test

Unit tests against synthetic `trail` lists: (1) one round with `batch=["a"]`, `legal_before=3`,
`workers=3` — assert `had_width_pressure is True` and `had_selection_pressure is False`. (2) final
`stop_reason="empty_batch"`, last trail entry `legal_before=2` — assert `had_stop_pressure is True`.
A/B check on real data: re-score this run's own captured
`dreams/iter_0002/v1/replay/{iter_0001,iter_0002}.json` trail files through the new function.
**Pass criterion**: both worlds report `had_choice_pressure=True` (via width and/or stop), where
today's `had_selection_pressure` is `False` for both.

## Risks

- A benign small batch (only one cell newly unlocked, no real choice) could register width
  pressure. Bounded: it's reported as an exact count alongside the raw `legal_before`/`workers`/
  `batch` numbers already in the trail, never gates anything automatically, and remains purely
  diagnostic.
- Folding three different judgment types into one `had_choice_pressure` boolean for `select()`'s
  tie classification could obscure which kind mattered. Mitigated by keeping
  `pressure_breakdown` per-kind counts alongside it, and leaving the original
  `had_selection_pressure` field untouched for any consumer that only needs branching contention.
