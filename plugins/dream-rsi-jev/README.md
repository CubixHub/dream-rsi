# Dream-RSI + Jev — how the variant works and how the Jev API is used

`dream-rsi-jev` is a variant plugin for [Dream-RSI](../../README.md). It keeps the main loop exactly as
it is and adds **TypeSafe System One (Jev)** typed judgments at six points. Nothing here is required by
the main plugin; disabling the variant returns the run to plain Dream-RSI.

## 1. What Jev is, in this context

[TypeSafe](https://docs.typesafe.ai) serves *System One* models. **Jev** is the flagship. Instead of
generating text, it answers small, typed questions about a piece of state and returns **probabilities**:

| Primitive | Question shape | Answer |
|---|---|---|
| **Noul** | a yes/no judgment | `{"noul": 0.83}` — P(yes) |
| **Choice** | pick one option from a defined set | `{"choice": "runtime", "probabilities": {...}, "confidence": 0.71}` |
| **Score** | position on 2–10 described, ordered levels | `{"score": 2.4, "probabilities": {"0":…,"3":…}, "confidence": 0.5, "legend": {...}}` |

A request carries a `state` (string or JSON), a `model` (`jev-latest`), and a map of independent
`questions`; all questions in one request are answered in parallel, typically in ~100 ms. Dream-RSI
uses only the HTTP API (no SDK, stdlib `urllib`), so the variant stays dependency-free.

```
POST https://api.typesafe.ai/v1/systemone
Authorization: Bearer $TYPESAFE_API_KEY
Content-Type: application/json

{"state": {"error": "IndexError: list index out of range", "stderr_tail": "..."},
 "model": "jev-latest",
 "questions": {
   "fail_class": {"type": "choice", "instructions": "Which kind of failure does `error` describe?",
                  "criteria": {"compile": "...", "runtime": "...", "invalid": "...", "timeout": "...", "env": "..."}},
   "repairable": {"type": "noul", "instructions": "Could a careful edit of the candidate artifact fix this failure?"}
 }}
```
```
{"model": "jev-1.13.0",
 "answers": {"fail_class": {"type": "choice", "choice": "runtime", "probabilities": {...}, "confidence": 0.71},
             "repairable": {"type": "noul", "noul": 0.83}},
 "usage": {"input_tokens": 240, "output_tokens": 12}}
```

Errors: `401` bad key, `422` bad request, `429`/`529` retry with backoff (the client does this for you).

## 2. Giving the variant your key

1. Create a key at <https://console.typesafe.ai/>.
2. Put it in **one** of these places (checked in this order):
   - environment variable `TYPESAFE_API_KEY`, or
   - `~/.config/dream-rsi/typesafe.env` with the single line `TYPESAFE_API_KEY=your-key`.

   The file is the better choice: it works for every harness (Claude Code, Codex, Kimi, DSH, headless
   workers, cron) and never touches the repo.
   ```bash
   mkdir -p ~/.config/dream-rsi
   printf 'TYPESAFE_API_KEY=%s\n' 'your-key-here' > ~/.config/dream-rsi/typesafe.env
   chmod 600 ~/.config/dream-rsi/typesafe.env
   ```
3. Verify: `dreamrsi-jev doctor` makes one live call and prints the model and a probability.
   `dreamrsi-jev status` on a run then shows `client: real (jev-latest)`.

Without a key the variant runs in **mock mode**: a deterministic stand-in that answers from a hash of the
question and state. It exercises every code path (tests, dry runs) but knows nothing; trees recorded in
mock mode carry placeholder judgments, so start a fresh run after adding the key. Force a mode with
`"jev": {"mock": true|false}` in `task.json` or `DREAMRSI_JEV_MOCK=1`.

Answers are cached in `.dream-rsi/jev-cache/` keyed by the request hash, so re-evaluating an unchanged
attempt costs nothing. Every call is fail-open: an error is recorded on the node (`metrics.jev.*_error`)
and the loop continues as plain Dream-RSI.

## 3. How Dream-RSI + Jev works

The main loop: a policy picks a batch of attempts → discovery agents write artifacts → the evaluator
scores them → nodes are recorded → the frozen tree is a replay world → the policy developer rewrites the
policy from replay feedback → the best version is redeployed. Replay is exact because **everything a
policy can observe was recorded once**.

The variant obeys two rules so that stays true:

1. A Jev judgment is made **at evaluation time and stored on the node** (`metrics.jev.*`, `tags`), or it is
   **between-round feedback** for the developer. Replay reads it like any score: free and exact.
2. No judgment is injected into the discovery prompt (paper §5.1: semantic guidance hurts) and none runs
   inside a policy's `solve()` (prefix-only and deterministic).

Policies read the enrichments through `Observation.metrics["jev"]` and `Observation.tags`, which are
revealed with the node (prefix-safe). Main-loop policies simply ignore them.

Where the six features sit in one round:

```
policy batch ─► agents write attempts ─► [2] novelty/mechanism   ─► duplicate? record `duplicate`, skip evaluator
                                         [6] beats-parent Score  ─► below min_p? record `screened`, skip evaluator
                                                                  ─► else evaluate, most promising first
                                         evaluator ([3] Jev rubric judge when task uses one)
                                         [1] failure triage on failures ─► fail_class + repairable_p
                                         node recorded with metrics.jev.* and tags
frozen world ─► replay v0..vM ─► [4] trajectory diagnosis in feedback.md ─► developer writes v(m+1)
                                 [5] candidate pre-screen (warn or reject) ─► replay & score ─► select
```

| # | Feature | Hook | Judgment | Stored | Default |
|---|---|---|---|---|---|
| 1 | Failure triage | enricher | Choice `fail_class`; Noul `repairable` | `metrics.jev.failure`, tag `jev:repairable`/`jev:hard`; overrides `fail_class` when confidence ≥ 0.6 | on |
| 2 | Novelty + mechanism | screener + enricher | Noul "repeat of a prior proposal?"; Choice over a mechanism taxonomy | `novelty_p`, `mechanism`, tag `mechanism:<label>`; repeat → `fail_class: duplicate`, evaluator skipped | on |
| 3 | Rubric judge | `evaluate = dreamrsi-jev-judge {node_dir}` | one Score per rubric dimension (+ optional Noul gate) in one request | `score` = Σ w·unit / Σ w in [0,1]; `metrics.jev.judge` | per task |
| 4 | Trajectory diagnosis | feedback | Nouls: serial batches, premature stop, over-pruning, wasted probes, starved repairable | table in `feedback.md` | on |
| 5 | Candidate pre-screen | candidate_screener | Nouls over the policy source for B.2 violations | `screen_notes`; `mode: reject` disqualifies ≥ 0.85 | on (warn) |
| 6 | Speculative screening | screener + cell_order | Score "beats parent?" (5 levels) | `p_beats_parent`; `< min_p` (0.15) → `fail_class: screened`; else evaluate best-first | **on** (toggle) |

Feature 6 is the only one that changes what gets recorded (score-less `screened` nodes), so it has its
own switch and should stay on or off for a whole run: `dreamrsi-jev toggle screening off`.

**Screening budget.** Skipping (duplicates and speculative screening together) is capped per round:
at most `screening_budget.max_skip_fraction` (0.5) of the batch, and at least `min_evaluated` (1) cell
always reaches the evaluator. This guarantees every round produces scored nodes even when the judge
dislikes a whole batch (observed live: content-free proposals were all flagged as repeats).

## 4. Commands

```
dreamrsi-jev init [--from-example jev-judge-task] [--screening-off]   # wire hooks into .dream-rsi/task.json
dreamrsi-jev status | doctor | enable | disable
dreamrsi-jev toggle <screening|novelty|failure_triage|diagnosis|candidate_screen> [on|off]
dreamrsi-jev-judge <node_dir> [--rubric rubric.json]                   # feature 3 evaluator
```
Claude Code: `/dream-rsi-jev:init`, `/dream-rsi-jev:toggle`, `/dream-rsi-jev:doctor`. The loop itself is
started exactly as before (`/dream-rsi:run`, `/prompts:dream-rsi-run`, `dreamrsi run`, MCP).

## 5. Writing a rubric (feature 3)

`rubric.json` in `.dream-rsi/`:
```jsonc
{"artifact": "solution.md", "state": {"problem": "problem.md"}, "max_chars": 12000,
 "gate": {"id": "on_topic", "instructions": "Is `artifact` a design note about …?", "min_p": 0.5},
 "dimensions": [
   {"id": "idempotency", "weight": 3, "instructions": "How well does `artifact` guarantee …?",
    "levels": ["no mechanism", "check-then-act window", "atomic dedup", "atomic dedup + crash replay"]},
   …]}
```
Levels must be concrete situations (2–10 per dimension). The composite is a weighted mean of each
dimension's expected level position, so scores are comparable across attempts and the whole rubric costs
one request per evaluation. `examples/jev-judge-task` is a complete example.

## 6. Configuration (`task.json: jev`)

`enabled` · `model` (`jev-latest`) · `mock` (null = auto) · `cache` · `timeout_sec` ·
`features.failure_triage.{override_fail_class, min_confidence}` ·
`features.novelty.{max_prior, excerpt_chars, full_detail_n, digest_chars, min_mechanism_confidence, duplicate_threshold, skip_duplicates, taxonomy}` ·
`features.judge.rubric` · `features.diagnosis.enabled` ·
`features.candidate_screen.{mode: warn|reject, reject_threshold}` ·
`features.speculative.{enabled, min_p, order_cells, artifact_chars}`.

## 7. What to measure once a key is in place

Same task, same budget, screening on vs off: best score, discovery-agent calls, evaluator wall time, and
how many `screened`/`duplicate` nodes were skipped. Then calibrate `min_p` and `duplicate_threshold`.
Design details and open questions: [docs/VARIANT-JEV.md](../../docs/VARIANT-JEV.md).
