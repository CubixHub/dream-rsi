---
name: dream-rsi-jev
description: Use when the user mentions Jev, TypeSafe, System One, or wants the Dream-RSI loop enhanced with typed judgments (failure triage, novelty/mechanism tags, a rubric judge evaluator, replay-trajectory diagnosis, candidate-policy screening, speculative pre-evaluation screening). Explains the variant's rules (judgments are recorded observations only; never prompt guidance; never inside a policy), the task.json `jev` section, the toggles, and mock vs real mode.
---

# Dream-RSI + Jev variant

A **variant** of Dream-RSI (plugin `dream-rsi-jev`, requires `dream-rsi`). It adds TypeSafe System One
(Jev) typed judgments — Noul (probability), Choice (distribution), Score (levels) — at six points:

| # | Feature | Hook | Recorded as | Default |
|---|---|---|---|---|
| 1 | Failure triage: fail_class Choice + repairable Noul on failed attempts | enricher | `metrics.jev.failure`, `repairable_p`, tag `jev:repairable`/`jev:hard`, may override `fail_class` | on |
| 2 | Novelty + mechanism: repeat Noul + taxonomy Choice; duplicates skip evaluation | screener + enricher | `metrics.jev.novelty_p`, `mechanism`, tag `mechanism:<label>`; `fail_class: duplicate` | on |
| 3 | Jev rubric judge as the evaluator (`dreamrsi-jev-judge`) | `task.json: evaluate` | `score` = weighted composite of Score levels, `metrics.jev.judge` | via rubric.json |
| 4 | Replay-trajectory diagnosis (serial batches, premature stop, over-pruning, wasted probes, starvation) | feedback | table in `feedback.md` for the policy developer | on |
| 5 | Candidate-policy pre-screen (absolute thresholds, bookkeeping decisions, singleton batches, nondeterminism, missing plan_grid, starvation) | candidate_screener | notes in score.json/feedback; `mode: reject` disqualifies | on (warn) |
| 6 | Speculative screening: Score "beats parent?" before evaluation; below `min_p` → skip; evaluate most promising first | screener + cell_order | `metrics.jev.p_beats_parent`, `fail_class: screened` | **on, toggle** |

## Invariants (why the main loop is untouched)
- Judgments are made **at evaluation time** and stored on the node, or **between rounds** as feedback.
  Replay reads them like any score: exact and free. Policies see them via `Observation.metrics["jev"]`
  and `tags` (prefix-safe).
- No judgment is injected into the discovery prompt (paper §5.1) and none runs inside `solve()`.
- Feature 6 is the only one that changes the recorded world (score-less `screened` nodes); keep it on
  or off for a whole run and compare (`dreamrsi-jev toggle screening off`).
- Fail-open: without a key the client is a deterministic **mock** (`dreamrsi-jev doctor` says which);
  errors are recorded in `metrics.jev.*_error` and the loop continues as plain Dream-RSI.

## Commands
`dreamrsi-jev init [--from-example jev-judge-task] [--screening-off]` · `status` · `doctor` ·
`toggle <feature> [on|off]` · `enable` / `disable` · `judge <node_dir>`. Claude Code: `/dream-rsi-jev:init`,
`/dream-rsi-jev:toggle`, `/dream-rsi-jev:doctor`. The loop runs exactly as before (`/dream-rsi:run`).

## Config (`task.json: jev`)
`enabled`, `model` (jev-latest), `mock` (auto), `cache`, `features.<name>.enabled`, `features.speculative.min_p`
(0.15), `features.novelty.duplicate_threshold` (0.10) / `taxonomy`, `features.candidate_screen.mode` (warn|reject),
`features.judge.rubric`. Key: `TYPESAFE_API_KEY` or `~/.config/dream-rsi/typesafe.env`.
