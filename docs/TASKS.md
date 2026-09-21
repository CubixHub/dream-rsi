# Build task list

Legend: [ ] todo · [~] in progress · [x] done · owner in parentheses.

## Phase 0 — Research & design
- [x] Read paper (§1–§7, App. B prompts), official repo, community impls, HN/press (lead)
- [x] DESIGN.md, SPEC.md, ARCHITECTURE.md, this list (lead)

## Phase 1 — Core runtime (`scripts/dream_rsi/`)
- [x] `tree.py` — DiscoveryTree/Node, cell ids, JSON load/save, freeze (lead)
- [x] `policy_api.py` — LLMDesignedMethod, SimResult, GridPlan, GridPlanningContext, `_budget_done`, `_record_curve`, `finalize_result` (lead)
- [x] `question.py` — Question facade (replay + online stepper), Observation, CellMeta, legality (lead)
- [x] `observation_signal.py` — the four helpers (lead)
- [x] `ast_gate.py` — allowlist validator (lead)
- [x] `policy_runner.py` — sandboxed subprocess runner for `solve`/`plan_grid`, JSON protocol (lead)
- [x] `replay.py` — replay one policy over one world → trajectory (lead)
- [x] `scoring.py` — Eq. 1, beta sweep, pareto (lead)
- [x] `evaluate.py` — run evaluator with timeout, parse score.json (lead)
- [x] `rollout.py` — iteration dir, plan_grid, node dir materialization, PROMPT.md rendering, record, finalize, manifest (lead)
- [x] `dream.py` + `feedback.py` — v0 eval, feedback/prompt rendering, accept, select (lead)
- [x] `state.py`, `log.py`, `report.py`, `cli.py`, `__main__.py` (lead)
- [x] `engines/mock.py`, `engines/headless.py` (lead)
- [x] `templates/policy_baseline.py` (paper's parallel-refine baseline, with beta + plan_grid) (lead)
- [x] `examples/toy-task/` problem + evaluator + baseline (lead)

## Phase 2 — Plugin surface
- [x] `plugin.json`, marketplace.json, `bin/dreamrsi` (lead)
- [x] agents: `discovery-agent.md`, `policy-developer.md` (lead)
- [x] commands: init/run/explore/dream/step/status/report/cancel/help (lead)
- [x] skill `dream-rsi` + references (lead)
- [x] hooks: hooks.json + 3 scripts (lead)
- [x] `workflows/dream-rsi-rollout.js` (lead)

## Phase 3 — Tests & validation
- [x] unit tests (tree, reveal, legality, determinism, scoring, gate, stepper resume, selection, state) (agent: tester)
- [x] `dreamrsi selftest` (mock engine, 2 iterations) passes (lead)
- [x] `claude plugin validate` passes; hook stdin tests (agent: plugin-validator)
- [x] docs review / README (lead; README.md written)
- [x] real in-session run with subagents engine on toy task (lead)

## Phase 4 — Install & handoff
- [x] `claude plugin marketplace add ~/dream-rsi` + install; verify `/dream-rsi:help` appears
- [x] README quickstart; memory note (Honcho MCP returned errors this session; conclusions not saved)

## Validation log (2026-09-20)
- `tests/run_tests.sh`: 130 tests OK (~9 s). `dreamrsi selftest`: PASS (mock engine, 2 iterations).
- In-session run (subagents engine, W=2, K1=2, M=2, toy task): 4 real discovery agents → world frozen → dream: v0 V=9.9700, developer v1 V=9.9775 (3 reveals vs 4) → v1 selected/deployed → `done`; Stop hook disarmed on completion.
- Fresh headless session: all 9 `/dream-rsi:*` commands, the skill, both agent types, the workflow and `dreamrsi` on PATH registered.
- Headless engine run (`claude -p` sonnet workers, W=2, K1=2, M=2, 1 iteration): completed in 19 min; 4 discovery calls (~$0.65 each) + 1 developer call (~$1.8); best 0.68 vs baseline 0.32; v1 tied v0 → incumbent retained (tie rule). Workers ran before the MCP-context trim; later runs are cheaper.
- Toy-task fix: discovery agents read the hidden target from `evaluate.py`; target is now seed-derived and the problem statement forbids evaluator inspection.

## Phase 6 — Jev variant (2026-09-21, dream-rsi-jev 0.1.0)
- [x] neutral extension points in main (`ext.py`), Observation.metrics/tags, fail classes screened/duplicate
- [x] variant plugin: client (HTTP+mock+cache), features 1–6, CLI, commands, skill, judge example, 11 tests
- [x] validation in mock mode (see docs/VARIANT-JEV.md); feature 6 default on, `toggle screening off`
- [ ] live validation with a TypeSafe key (`dreamrsi-jev doctor`), threshold calibration

## Phase 5 — Multi-harness (2026-09-20, v1.1.0)
- [x] `workers.py` worker builders (claude/codex/kimi/kimi-cli/dsh/custom) + `engines.HeadlessEngine` refactor
- [x] `mcp_server.py` + `bin/dreamrsi-mcp` (9 tools) — verified through Codex, Kimi Code and DSH MCP clients
- [x] `honcho.py` optional milestone logging (v3 REST) — verified: messages from kimi/dsh runs in session `dream-rsi-toy-task`
- [x] `integrations/` (Codex prompts, Kimi agents + Stop hook, kimi-cli agent.yaml, DSH preset + MCP row) + `bin/dreamrsi-install-harness` — installed on this machine
- [x] Real worker loops: full 1-iteration loops completed with `--worker dsh`, `--worker codex`, `--worker kimi` (logs in `~/dream-rsi-worker-*`); Honcho received iteration_frozen / dream_started / policy_selected / run_done for each
- [ ] kimi-cli live validation blocked: API key expired (`kimi-cli login` needed); config installed
- [x] Codex gotcha: MCP calls need `default_tools_approval_mode = "auto"` AND a full-access sandbox (Codex auto-rejects under `approval_policy=never` otherwise)
- [x] tests for workers/mcp/installer/honcho — suite now 172 tests; MCP isError bug found by tests and fixed
