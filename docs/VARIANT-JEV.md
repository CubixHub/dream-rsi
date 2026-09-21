# Dream-RSI + Jev — the TypeSafe System One variant (`plugins/dream-rsi-jev`)

Status: v0.1.0 (2026-09-21), built and validated in mock mode and live against `jev-latest` (see "Live validation").
The main loop (`plugins/dream-rsi`) is unchanged in semantics; it gained only neutral, empty-by-default
extension points (`scripts/dream_rsi/ext.py`).

## Principle

TypeSafe's System One model (Jev) returns **typed judgments with probabilities** — Noul (P(yes)),
Choice (distribution over options), Score (probability-weighted position on described levels) — in about
100 ms, instead of generated text. Dream-RSI's replay simulator is exact only because every observation
a policy can see was **recorded once**. So the variant follows two rules:

1. A judgment is made **at evaluation time** and stored on the node (`metrics.jev.*`, `tags`), or it is
   **between-round feedback** for the policy developer. Replay reads it like a score: free and exact.
2. No judgment is injected into the discovery prompt (paper §5.1: semantic guidance underperforms), and
   none runs inside a policy's `solve()` (prefix-only, deterministic).

Policies see the enrichments through `Observation.metrics["jev"]` and `Observation.tags` (revealed with
the node, so prefix-safe). Main-loop policies ignore them.

## The six features

| # | Feature | Hook (dream_rsi.ext) | Questions | Recorded | Default |
|---|---|---|---|---|---|
| 1 | **Failure triage** | enricher | Choice `fail_class` ∈ {compile, runtime, invalid, timeout, env}; Noul `repairable` | `metrics.jev.failure{fail_class, confidence, probabilities, repairable_p}`, tag `jev:repairable`/`jev:hard`; `fail_class` overridden when confidence ≥ `min_confidence` (0.6) | on |
| 2 | **Novelty + mechanism** | screener + enricher | Noul `repeat` vs prior proposals; Choice `mechanism` over a taxonomy (data-structure, algorithm, parameter-tuning, parallelism, numerics, bugfix, hybrid, other) | `metrics.jev.novelty_p`, `mechanism`, tag `mechanism:<label>`; a repeat (`novelty_p < duplicate_threshold`, 0.10) is recorded as `fail_class: duplicate` **without running the evaluator** | on |
| 3 | **Jev rubric judge** | `task.json: evaluate = dreamrsi-jev-judge {node_dir}` | one Score per rubric dimension (2–10 described levels) + optional Noul gate, in one parallel request | `score` = Σ w·unit / Σ w ∈ [0,1]; `metrics.jev.judge.dimensions` | per task (`rubric.json`) |
| 4 | **Trajectory diagnosis** | feedback | Nouls: serial_batches, premature_stop, over_pruning, wasted_probes, starved_repairable, per replayed world | table appended to `feedback.md` for the developer | on |
| 5 | **Candidate pre-screen** | candidate_screener | Nouls over the module source: absolute_thresholds, decides_on_bookkeeping, singleton_when_many, nondeterministic, no_plan_grid, permanent_starvation | `score.json.screen_notes`; `mode: reject` disqualifies when any p ≥ `reject_threshold` (0.85) | on, `warn` |
| 6 | **Speculative screening** | screener + cell_order | Score `beats_parent` (5 levels) from problem, parent proposal/score, this proposal, artifact excerpt | `metrics.jev.p_beats_parent`; below `min_p` (0.15) → `fail_class: screened`, evaluator not run; otherwise evaluate most promising first | **on** (toggle) |

Feature 6 is the only one that changes the recorded world (score-less `screened` nodes), so it has its
own switch — `dreamrsi-jev toggle screening off` — and should be held constant for a whole run when
comparing. The intended experiment: same task, same budget, screening on vs off; compare best score,
agent calls and evaluator wall time.

## Layout

```
plugins/dream-rsi-jev/
  bin/dreamrsi-jev            init | enable | disable | toggle <feature> [on|off] | status | doctor | judge
  bin/dreamrsi-jev-judge      rubric evaluator (feature 3)
  scripts/dream_rsi_jev/      client.py (HTTP + mock + cache) · config.py · context.py · enrich.py (1)
                              screen.py (2, 6) · judge.py (3) · feedback.py (4) · candidate_screen.py (5) · cli.py
  commands/ init.md toggle.md doctor.md     skills/dream-rsi-jev/SKILL.md
  examples/jev-judge-task/    design-note task judged by a 4-dimension rubric (+ gate)
  tests/                      11 tests (mock client)
```

`dreamrsi-jev init` wires the hooks into the run's `task.json`:
```jsonc
"jev": {"enabled": true, "model": "jev-latest", "mock": null, "cache": true, "features": {...}},
"extensions": {"paths": ["<plugin>/scripts"], "screeners": ["dream_rsi_jev.screen:screen"],
               "enrichers": ["dream_rsi_jev.enrich:enrich"], "feedback": ["dream_rsi_jev.feedback:feedback"],
               "candidate_screeners": ["dream_rsi_jev.candidate_screen:screen_candidate"],
               "cell_order": "dream_rsi_jev.screen:cell_order"}
```
`dreamrsi-jev disable` removes them; the run continues as plain Dream-RSI.

## Client, mock and cache

- Real: `POST https://api.typesafe.ai/v1/systemone` with `Authorization: Bearer $TYPESAFE_API_KEY`
  (or `~/.config/dream-rsi/typesafe.env`), model `jev-latest`, retries on 429/529, answers cached under
  `.dream-rsi/jev-cache/` keyed by the request hash (repeat evaluations cost nothing).
- Mock (`jev.mock: true`, `DREAMRSI_JEV_MOCK=1`, or automatically when no key): deterministic answers
  from a hash of (question, state). It exercises every path and keeps tests reproducible; it knows nothing.
  `dreamrsi-jev doctor` reports which client is active and makes one live call when a key exists.
- Fail-open: a Jev error is recorded (`eval/jev_error.json`, `metrics.jev.failure_error`) and the loop
  continues as plain Dream-RSI.

## Validation (mock mode)

- Toy task, mock engine, all hooks: every node carries `p_beats_parent`, `novelty_p`, `mechanism`;
  a failed attempt gets `failure.repairable_p` and a triaged `fail_class`; `feedback.md` has the diagnosis
  table; `v1/score.json` has candidate-screen notes; no extension warnings.
- Screening: with `min_p` raised, attempts are recorded as `screened` (no score, tag `jev:screened`);
  with `toggle screening off`, none are and no `p_beats_parent` is computed.
- Duplicates: with `duplicate_threshold` raised, repeats are recorded as `duplicate` without evaluation.
- `disable` restores a run with no `jev` metrics. Judge example: baseline scores in [0,1] with four
  dimensions; missing artifact → `no_artifact`. Main suite unchanged (176 tests).

## Live validation (2026-09-21, key present)

- `dreamrsi-jev doctor`: live call OK (`jev-latest`, urgency Noul 0.95 on an urgent message).
- Rubric judge on the deliberately weak baseline note: composite 0.23; idempotency at level 1.1
  ("check-then-act window", confidence 0.9), operability 0.02 (no metrics), failure_modes 0.34,
  concision 1.04, gate 0.90. This matches a human reading of the note.
- Toy task with the mock engine's content-free proposals: novelty 0.04–0.06 for every attempt → all
  flagged as repeats. Correct, but it produced a round with no scores; fixed with the per-round
  **screening budget** (`max_skip_fraction` 0.5, `min_evaluated` 1).
- Candidate screen on the mock policy library flagged `nondeterministic=0.59` (warn only).
- 14 cached requests; no extension warnings.
- **Live end-to-end with real discovery agents** (judge task, W=2, K1=1, M=2, Claude Sonnet subagents):
  two design notes scored 0.908 and 0.906 against the baseline's 0.242; per-dimension verdicts matched a
  human reading (idempotency 3.00, failure_modes ~3, operability 2.00 = metrics+alerts+runbook without a
  rollout plan, concision ~1.9); speculative screening rated both 0.98 to beat the parent; novelty 0.41–0.44
  (distinct from baseline, overlapping each other, not duplicates); the developer's v1 used the Jev
  observations (`p_beats_parent`, `novelty_p`, `mechanism`, `repairable_p`) in its portfolio rule, passed
  the candidate screen with no concerns ≥ 0.5, and tied v0 on this two-node world (incumbent retained).
  9 cached System One requests for the whole iteration; no warnings. Run dir: `~/dream-rsi-jev-demo`.

## Open questions for the live model

Calibration of `min_p` and `duplicate_threshold` on a real task; whether `override_fail_class` should
default on; mechanism taxonomy per domain (config); cost per node (≈ 3–4 System One requests) versus the
evaluator it saves. These are the experiments to run once a key is in place.
