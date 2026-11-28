# Changelog

## 1.6.0 — 2026-10-26 (native DiscoveryRSI research-hypothesis loop)
- **DiscoveryRSI loop** (arXiv:2610.23839, Gen-Verse) as a second loop type of this plugin, sharing its workers, memory layer, hooks, MCP server and harness installers: package `scripts/discovery_rsi/`, CLI `bin/discoveryrsi`, commands `/dream-rsi:discover-{init,run,step,status,report,credit,replay,cancel}`, agents `discoveryrsi-{lead,generation,evolution,critique,progress,compiler,harness-editor}`. Design and the paper-section → module map are in `docs/DISCOVERY-RSI.md`.
- **Hypotheses** are versioned objects (claim, investigation plan, decision criteria support / weaken / unclear, alternative explanations, evidence) in an append-only research DAG with linked contribution / assessment / compilation records and content hashes.
- **Blinded critique**: author, harness, model, lineage and round are stripped structurally, and known harness and model identifiers are also scrubbed from free text, with word boundaries (a documented residual: proper nouns equal to a harness name are redacted). Progress judgments are ancestor-aware.
- **Hypothesis credit** (paper Appendix B): a pairwise comparison model with Gaussian posteriors, bounded hypothesis weights, and contributor credit with caps, duplicate suppression and family budgets ("ancestry or participation alone earns no credit"). Hand-verified against the paper; the 5 PAPER-GAPs are documented. `export-sft` writes the credit-weighted training artifact; no parametric training happens here.
- **Harness replay**: role-prompt edits from diagnosed runs are accepted only by matched development evaluation (the incumbent stays eligible). Whole-line section patching plus a template-integrity guard reject any candidate that drops a required `$placeholder`. Then **rediscovery** on fresh questions.
- **Compiler**: selected plans become a documented JSON investigation spec, a generalization of the paper's Harbor tasks.
- **Mixed worker pool + agy default** for every role (default worker `agy`: lead / critique / progress / compiler `gemini-4-argon-high`, generation / evolution `gemini-3.8-flash-high`), with per-harness credit share in `report`. **All three memory backends** (Honcho `{harness}-discovery-<role>` peers plus the shared pool, LLM Wiki, Cognee recall and end-of-run ingest).
- **`export-wiki`**: hypotheses become LLM Wiki `thesis` pages in the Hypothesis format. Every scalar is quoted and whitespace-collapsed (injection-safe), slugs are unique (`--force` to overwrite), links point only to existing pages, and the export makes idempotent `index.md` and `log.md` entries. Verified with a real target wiki's lint: 0 errors.
- Independent review: MERGEABLE AFTER FIXES (2 blockers: frontmatter injection, substring section patching; 3 should-fix). All fixed with regression tests; re-review closed everything, and the last finding (word-boundary scrub) was fixed in `04574e7`.
- Tests: 390 main (+ 16 jev); `discoveryrsi selftest`. Live smoke with the agy worker (lead → generation → compiler) produced a falsifiable hypothesis and an investigation package.

## 1.5.0 — 2026-10-26 (continual-learning memory layer: Honcho + LLM Wiki + Cognee; mixed worker pool)
- **Mixed worker pool**: `agent.worker` (and `--worker`) may now name more than one headless harness —
  `"claude,agy"`, `["claude","agy"]`, or a weighted `{"claude":2,"agy":1}`/`"claude:2,agy:1"` —
  assigned to discovery cells deterministically (round-robin by position; unavailable harnesses are
  dropped with one warning, raises if none remain). The single-string form is unchanged. Developer
  stays single-harness (`agent.developer_worker`, default = pool's first entry);
  `agent.worker_models` adds per-harness, per-role models (e.g. agy's `gemini-3.8-flash-high` for
  discovery, `gemini-4-argon-high` for developing). `DREAMRSI_DEFAULT_WORKER` env / `agent.
  default_worker` sets the worker when none is given; `dream-rsi:init` writes it into new tasks.
- **Contribution record** (DiscoveryRSI, arXiv:2610.23839): every `tree.json` node now carries
  `harness`/`harness_model` (default `"claude"`/`null`, old runs still load); `dreamrsi report` adds
  a per-harness table (attempts, valid rate, best/mean score) once more than one harness has run.
- **Harness-aware memory**: Honcho peers are harness-named (`<harness>-dream-discovery`/
  `-developer`, e.g. `agy-dream-discovery`); lessons are recorded under the node's own harness peer;
  recall queries both that peer and the shared, harness-agnostic `dream-rsi-pool` peer (was
  `claude-dream-orchestrator`) so harnesses learn from each other but stay attributable; the LLM
  Wiki lessons table and Cognee per-iteration materials gain a harness column.
- Re-verified the `agy` worker against Antigravity CLI 1.4.7 (command shape unchanged since 1.3.1;
  `--effort` available via the existing `agent.worker_args` passthrough, no new config key needed).
  **Live smoke**: a real `claude,agy` mixed-pool 1-iteration toy-task run completed end to end in a
  throwaway project dir — both harnesses produced valid artifacts and well-formed `lessons.json`
  (agy's attempt scored highest and became the run's best artifact); `tree.json`/`agent_result.json`
  correctly recorded `harness="agy"`/`"claude"` per cell.
- New/extended tests: `workers.py` pool + model-resolution helpers, a fake-`agy`-on-PATH
  re-verification (argument construction, JSON parsing, timeout), `materialize_batch`'s harness
  assignment (headless vs. in-session, availability fallback), `Node.harness` round-tripping,
  `report.py`'s per-harness table, and harness-aware Honcho peer templating/dual-peer recall
  querying — 290 main tests total (up from 250).
- Public API note for downstream consumers (e.g. the native DiscoveryRSI port importing
  `dream_rsi.workers`/`dream_rsi.memory`): `workers.run_worker`, `workers.worker_available`, and
  `memory.render_recall_section` keep their existing call signatures (the latter gains one optional
  `harness="claude"` keyword, defaulting to the prior behaviour). `MemoryConfig`'s default
  `discovery_peer`/`developer_peer` values are now `"{harness}"`-templates and
  `orchestrator_peer`'s default changed from `claude-dream-orchestrator` to `dream-rsi-pool` — a
  default-value change, not a signature change, but worth knowing if anything depended on the old
  literal string. `engines.HeadlessEngine` no longer exposes a single `self.worker` attribute
  (replaced by `self.pool`/`self.dev_harness`) — internal, but noted since the class is public.
- New `memory.py` (recall) and `memory_record.py` (record) — stdlib HTTP, no LLM calls, fail-open:
  discovery/policy-developer prompts get a bounded `## Prior learnings (memory)` section from Honcho
  conclusions + LLM Wiki page search; agents may write `lessons.json` (`{lesson, kind, applies_when,
  does_not_apply_when, evidence, confidence}`) alongside their output; every recorded attempt/revision
  posts a Honcho message, every frozen iteration distills lessons into deduped Honcho conclusions and
  syncs one LLM Wiki page per run (`wiki/synthesis/dream-rsi-<task>.md`, never under `raw/`).
- Honcho workspace resolution: `HONCHO_WORKSPACE_ID`/`HONCHO_WORKSPACE` env, else the project's
  `.mcp.json`, else `infra`; the retired `dev` workspace is refused and falls back to `infra`.
- New CLI: `dreamrsi memory check` (reachability + resolved workspace/session/wiki project, no
  secrets), `dreamrsi memory recall "<query>"` (prints what would be injected). `dreamrsi status` /
  `report` and the SessionStart hook surface the resolved Honcho workspace/session (and, in the hook,
  the detected wiki project).
- `task.json` gains a `memory.honcho.{recall_enabled,record_enabled,...}` and `memory.llm_wiki.*`
  block (each `true`/`false`/`"auto"` — auto means on when reachable), written by `dream-rsi:init`.
  `DREAMRSI_NO_MEMORY=1` hard-disables every backend regardless of config.
- `prompts/exploration.md` and `prompts/policy_development.md` gain `$memory_recall` and (developer
  prompt) `$lessons_file`; `agents/discovery-agent.md`, `agents/policy-developer.md` and the
  Kimi/kimi-cli integration prompt copies document the optional `lessons.json` output (missing/
  malformed never fails the attempt/revision). The Antigravity CLI (`agy`) agents are generated from
  the base agent files at install time and inherit this automatically; the jev variant renders no
  prompts of its own and inherits both halves through the shared rendering path.
- Self-discovered during implementation: a reachable local Honcho/LLM Wiki plus ambient
  `HONCHO_WORKSPACE_ID`/`HONCHO_WORKSPACE` env vars (set by whatever project a shell happens to be
  wired to) made the default `"auto"` memory layer write real session/message data during ordinary
  test runs. Fixed with a hard `DREAMRSI_NO_MEMORY=1` kill-switch (set by both `run_tests.sh` scripts)
  plus hermetic defaults in the test helpers and `dreamrsi selftest`; 27 new tests against local stub
  HTTP servers (223 main tests total).
- Added **Cognee** as a third memory backend (`memory_cognee.py` + standalone `cognee_runner.py`, no
  HTTP server — driven as a subprocess of the cognee-mcp venv's interpreter): recall adds a
  `### Source passages (Cognee)` sub-section (`SearchType.CHUNKS`, vector-only, no LLM call, hard
  ≤20s timeout) to the same `## Prior learnings` block; writes ingest durable artifacts (iteration
  summaries, winning proposals, lessons — never whole node trees) into a Cognee dataset via `add` +
  `cognify`, **detached**, guarded by `.dream-rsi/cognee_ingest.lock`. Cognee's graph DB is
  single-writer: a concurrent search fails with a lock error, treated as a normal fail-open recall
  skip; writes therefore default to `memory.cognee.write=end_of_run` only (never `per_iteration`,
  which would lock the graph during the next iteration's recall). Dataset defaults to the project
  directory name, lowercased/slugged; `dev` and any `restricted*` dataset are refused for writes.
  New `dreamrsi memory ingest [--dry-run]`; `memory check`/`recall` report the Cognee block too.
  27 more tests against a local fake runner script (never the real venv/data) — 250 main tests total.
- Fix (verified live): `cognee.cognify()` with no `chunk_size` auto-sizes chunks as `min(embedding
  limit, LLM context / 2)` — with MiniMax M3's 1M context a whole document became one chunk, so
  CHUNKS search returned one 126K-char hit. `cognee_runner.py add-cognify` now passes `chunk_size`
  explicitly (new `memory.cognee.chunk_size`, default 800 tokens); `search_chunks()` also caps any
  oversized hit (1500 chars) as a second line of defense. 294 main tests total.
- Fix (found from a leftover session in a real Honcho workspace): a headless worker subprocess
  (`claude -p`, `agy -p`, ...) inherited this process's environment, including the **Honcho Claude
  Code plugin's** own ambient hooks + `HONCHO_WORKSPACE`/`HONCHO_WORKSPACE_ID` — distinct from
  Dream-RSI's own memory layer above — so the plugin recorded the worker's raw discovery/developer
  prompt as a message from the user's own Honcho peer on every Claude-worker run. `workers.
  run_worker` now sets `HONCHO_ENABLED=false` in every worker's child env by default (harmless where
  the plugin isn't installed); opt back in per task with `agent.worker_honcho_hooks: true`, or
  override individual env vars with `agent.worker_env` (merged last, always wins over both the
  default and the opt-out). 327 main tests total.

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
