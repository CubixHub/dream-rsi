# iter 4 / b00a00

Judge score: 0.960103 · novelty 0.78 · mechanism bugfix

## Weakness

`select()`'s evidence-free-tie diagnostic (`dream.py:367-376`) has two coupled defects. First, it
always reads pressure data from the incumbent: `v0_score = read_json(os.path.join(version_dir(task,
t, 0), "score.json"))`, then `n_pressure = sum(1 for w in v0_score.get("per_world", []) if
w.get("had_selection_pressure"))` — hardcoded index `0`, never `winner_m`, even though every
version's own `evaluate_version` call already writes its own `per_world` with its own
`had_selection_pressure` per world (`dream.py:70-71`). Second, the check that consumes `n_pressure`
only runs when the incumbent wins: `contention["evidence_free_tie"] = (winner_m == 0 and n_pressure
== 0 and len(scored) > 1)` (`dream.py:373`). When a challenger wins (`winner_m != 0`) — the one
event that actually overwrites `task.policy_file()` and deploys a new policy — the check is skipped
entirely, regardless of how uninformative that challenger's own replay was.

This run's own data shows the check firing only because the incumbent happened to win:
`dreams/iter_0003/selection.json` — `"winner": "v0"`, developer `m=1` lost 0.9519 vs 0.9366,
`contention.evidence_free_tie: true`, `worlds_with_selection_pressure: 0`. Had that 0.0153 margin
instead favored `v1`, `winner_m == 0` would be `false`, so `evidence_free_tie` would compute
`false` by construction — not because `v1`'s replay showed real choice-pressure, but because the
guard never looks. The two prior extensions of this mechanism — iter2 `b00a01`
(`retest_carried_forward`, unmerged) and iter3 `b00a00` (branch/width/stop pressure types,
unmerged) — both keep the `winner_m == 0` guard and both keep sourcing pressure from `v0`'s own
`per_world`. Neither fixes this asymmetry; it is a distinct, previously unflagged bug.

## Mechanism

In `select()`, replace the hardcoded `version_dir(task, t, 0)` with `version_dir(task, t,
winner_m)` when reading the score used for the contention check, and drop the `winner_m == 0`
condition from `evidence_free_tie` so it evaluates purely on `n_pressure == 0 and len(scored) > 1`
for whichever version actually won. Add `contention["promoted_challenger"] = winner_m != 0`. Add
one config key, `selection.require_pressure_to_promote` (bool, default `False`, in `config.py`'s
`selection` dict next to `metric`). When `True` and `evidence_free_tie and winner_m != 0`: set
`winner_m = 0` before the `src_path`/`task.policy_file()` write (so the incumbent's own source is
deployed, unchanged from today's non-flagged path), set `contention["promotion_blocked"] =
{"blocked_version": <original winner_m>}`, and append
`" [promotion blocked: v{orig} showed no selection-choice pressure in any world]"` to `note`. The
per-version `score.json`/history archive writes (`dream.py:353-358`) are untouched — the blocked
candidate's source is still archived exactly as today.

## Expected effect

This is a measurement-fidelity fix, not a search-mechanism change: it makes the existing
evidence-free diagnostic report truthfully for every winner, not only the ~50% of cycles
(2/3 observed dream cycles in this run had `winner_m != 0`) where the incumbent happens to win.
Measured directly against this run's own archived `dream_state.json`/`score.json` files:
re-running `select()`'s contention computation over each past iteration's already-scored versions
should flip `evidence_free_tie` from `false` to `true` for exactly the cycles where `winner_m !=
0` and that winner's own `per_world` shows zero pressure. With the gate enabled, evidence-free
policy churn — promotions with `worlds_with_selection_pressure: 0` — should drop to zero, at the
cost of occasionally deferring a real, efficiency-driven improvement (see Risks) by one cycle.

## Invariants

Replay exactness is untouched — no observation is replayed or recorded twice, this only re-reads
already-written `score.json` files. Prefix-only determinism is untouched — `policy_runner.py` and
`_policy_child.py` are not touched. No semantic guidance reaches the discovery prompt — this runs
only in the dream-phase `select()` step, after replay, writing only to `selection.json`/`note`,
the same developer-facing channel the parent mechanism already uses. Fail-open: with the new flag
at its default `False`, `winner_m == 0` cycles are byte-identical to today (same source file read,
same `n_pressure` value), and `winner_m != 0` cycles only gain an additional, non-blocking
`contention` field — no deploy path changes. Main-loop semantics: the one deliberate semantic
change is gated behind `require_pressure_to_promote=True` — argued because promoting a policy
whose replay never exercised branch, width, or stop choice on any world provides zero evidence the
new behavior generalizes, so deferring to the incumbent for one more cycle is strictly safer than
today's unconditional promotion, and it can only ever fall back toward the already-running
incumbent, never toward an untested version.

## Implementation sketch

`dream.py::select()`: change the hardcoded `version_dir(task, t, 0)` to `version_dir(task, t,
winner_m)` (~1 line); drop `winner_m == 0` from the `evidence_free_tie` expression (~1 line); add
`contention["promoted_challenger"]` (~1 line); add the gate block re-assigning `winner_m` before
`src_path` is computed, with the `promotion_blocked` note (~10 lines). `config.py`: one new key in
the `selection` dict (~1 line). No new files, no schema migration — `contention` already accepts
new keys everywhere it's read (`.get(...)`). Total under 20 lines in two files.

## Acceptance test

Unit test with two synthetic `score.json` fixtures: `v0` with `per_world` pressure `True`, `v1`
with `per_world` pressure `False` and a higher `V`. Run `select()`: assert `winner_m == 1`,
`contention["evidence_free_tie"] is True`, `contention["promoted_challenger"] is True` (today's
code asserts `False` for the first two). Second run with `selection.require_pressure_to_promote =
True` on the same fixtures: assert `winner_m == 0`, `task.policy_file()` content equals `v0`'s
source, `contention["promotion_blocked"]["blocked_version"] == 1`. Pass criterion: both assertions
hold and a `require_pressure_to_promote=False` re-run on `winner_m == 0` fixtures is byte-identical
to the current `selection.json` output.

## Risks

The gate can defer a real, legitimate efficiency win (as in `dreams/iter_0002`, where fewer probes
at equal best score won on `V`'s `-β1·N` term with zero branch pressure) by one cycle. Bounded: the
flag defaults `False`, so no run is affected unless opted in, and even when enabled the deferred
candidate's source is already archived to `policies/history/` unconditionally, so nothing is lost —
it remains eligible to win again once the next dream round's fresh replay produces new evidence.
