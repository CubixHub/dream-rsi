# Changelog

## 1.4.0 — 2026-09-21 (Antigravity CLI; Jev variant 0.3.1)
- **Antigravity CLI (`agy`)** support: `dreamrsi-install-harness agy` builds the plugin directory
  `~/.gemini/config/plugins/dream-rsi/` (skills, `dream-rsi-orchestrator` main agent, `dream-rsi-discovery` and
  `dream-rsi-policy-developer` subagents, `Stop` hook) and registers the MCP server in `~/.gemini/config/mcp_config.json`;
  headless worker `--worker agy` (`agy -p … --output-format json --dangerously-skip-permissions`), result JSON parsed.
- Both plugins ship a root `plugin.json` so `agy plugin install/validate <dir>` accepts them directly.
- Tests: agy worker command + result parsing, installer target, Stop-hook contract (189 main tests).

## 1.3.0 — 2026-09-21 (self-run iterations 3–4; Jev variant 0.3.0)
- Replay records `legal_at_stop`; `replay.pressure_signals` adds **width** and **stop** choice pressure next to
  branch pressure; `selection.json.contention` is measured on the *winner*, carries a `pressure_breakdown`,
  flags evidence-free promotions (`promoted_challenger`), and the new `selection.require_pressure_to_promote`
  (default false) keeps the incumbent instead of deploying an evidence-free challenger.
- Developer prompt: only the latest version's feedback is inlined; earlier versions of the cycle are one-line
  digests (the template already points at `$history_dir/v*/`).
- `dreamrsi run` waits on `busy` / `evaluating` (multi-harness contention) instead of exiting 2.
- Jev 0.3.0: `feedback.py` reads `metrics.jev.failure.repairable_p` (the `starved_repairable` diagnosis was
  blind); novelty screening sends tiered priors (`features.novelty.{full_detail_n, digest_chars,
  min_mechanism_confidence}`), roughly halving its token cost.
- docs/SELF-RUN-2026-09-21.md: iterations 3–4, findings 11–16, eight more proposals; 200 tests.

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
