# Changelog

## 1.2.1 — 2026-09-21 (improvements discovered by the system's own self-run)
- `grid.cold_start_margin` (1): cold-start grid has W+1 roots so iteration-1 dreaming can discriminate
  policies; replay reports `had_selection_pressure`; `selection.json.contention` marks evidence-free ties.
- `branch_failed_hard` no longer counts unevaluated/repairable/saturation observations as hard failures.
- Jev variant: confidence-weighted judge composite (`confidence_floor`), diagnosis `min_rounds` gate,
  Jev cost ledger (`jev_call` events + report table), triage provenance (`harness_fail_class`).
- docs/SELF-RUN-2026-09-21.md with the twelve proposals; EXPANSIONS E19–E22.

## 1.2.0 — 2026-09-21
- New variant plugin `dream-rsi-jev` (TypeSafe System One / Jev): six features as recorded observations
  and feedback; mock client when no key; `dreamrsi-jev` CLI; rubric-judge evaluator; 11 tests.
- Main runtime: neutral extension points (`ext.py`: screeners, enrichers, feedback, candidate_screeners,
  cell_order), `Observation.metrics/tags`, new fail classes `screened`/`duplicate`. Defaults are empty;
  behaviour unchanged (176 tests).

## 1.1.1 — 2026-09-21
- Slow-evaluator fix (reported from DSH): `dreamrsi step --async` / MCP `dreamrsi_step` never block on
  evaluation — a detached evaluator runs and `step` returns `evaluating` with progress until it is done.
- Evaluation is parallel (`eval_parallelism`, default W) and idempotent (`dreamrsi evaluate [cells]`,
  MCP `dreamrsi_evaluate`); a cell scored for the same artifact is never re-evaluated.
- Run lock (`.dream-rsi/LOCK`): a concurrent `step` returns `busy` instead of racing / double-recording.
- All harness instructions handle `evaluating` and `busy`.

## 1.1.0 — 2026-09-20
- Codex CLI, Kimi Code CLI, kimi-cli and DSH (web / tui / headless) integrations: `dreamrsi-install-harness`.
- `dreamrsi-mcp` stdio MCP server (9 tools) so every harness drives the loop natively.
- Headless worker engines: `dreamrsi run --engine headless --worker claude|codex|kimi|kimi-cli|dsh|custom`.
- Optional Honcho milestone logging (`memory.honcho`).
- 172 tests; MCP error-signalling fix.

## 1.0.0 — 2026-09-20
- Claude Code plugin: commands, agents, skill, hooks (self-continuing loop), Workflow script.
- Runtime: discovery trees, replay simulator, sandboxed policy execution, Equation 1 + beta sweep,
  online stepper, dreaming state machine, mock engine, toy task, 130 tests.
