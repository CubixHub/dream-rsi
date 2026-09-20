# Build task list

Legend: [ ] todo · [~] in progress · [x] done · owner in parentheses.

## Phase 0 — Research & design
- [x] Read paper (§1–§7, App. B prompts), official repo, community impls, HN/press (lead)
- [x] DESIGN.md, SPEC.md, ARCHITECTURE.md, this list (lead)

## Phase 1 — Core runtime (`scripts/dream_rsi/`)
- [ ] `tree.py` — DiscoveryTree/Node, cell ids, JSON load/save, freeze (lead)
- [ ] `policy_api.py` — LLMDesignedMethod, SimResult, GridPlan, GridPlanningContext, `_budget_done`, `_record_curve`, `finalize_result` (lead)
- [ ] `question.py` — Question facade (replay + online stepper), Observation, CellMeta, legality (lead)
- [ ] `observation_signal.py` — the four helpers (lead)
- [ ] `ast_gate.py` — allowlist validator (lead)
- [ ] `policy_runner.py` — sandboxed subprocess runner for `solve`/`plan_grid`, JSON protocol (lead)
- [ ] `replay.py` — replay one policy over one world → trajectory (lead)
- [ ] `scoring.py` — Eq. 1, beta sweep, pareto (lead)
- [ ] `evaluate.py` — run evaluator with timeout, parse score.json (lead)
- [ ] `rollout.py` — iteration dir, plan_grid, node dir materialization, PROMPT.md rendering, record, finalize, manifest (lead)
- [ ] `dream.py` + `feedback.py` — v0 eval, feedback/prompt rendering, accept, select (lead)
- [ ] `state.py`, `log.py`, `report.py`, `cli.py`, `__main__.py` (lead)
- [ ] `engines/mock.py`, `engines/headless.py` (lead)
- [ ] `templates/policy_baseline.py` (paper's parallel-refine baseline, with beta + plan_grid) (lead)
- [ ] `examples/toy-task/` problem + evaluator + baseline (lead)

## Phase 2 — Plugin surface
- [ ] `plugin.json`, marketplace.json, `bin/dreamrsi` (lead)
- [ ] agents: `discovery-agent.md`, `policy-developer.md` (lead)
- [ ] commands: init/run/explore/dream/step/status/report/cancel/help (lead)
- [ ] skill `dream-rsi` + references (lead)
- [ ] hooks: hooks.json + 3 scripts (lead)
- [ ] `workflows/dream-rsi-rollout.js` (lead)

## Phase 3 — Tests & validation
- [ ] unit tests (tree, reveal, legality, determinism, scoring, gate, stepper resume, selection, state) (agent: tester)
- [ ] `dreamrsi selftest` (mock engine, 2 iterations) passes (lead)
- [ ] `claude plugin validate` passes; hook stdin tests (agent: plugin-validator)
- [ ] docs review / README (agent: docs)
- [ ] real in-session run with subagents engine on toy task (lead)

## Phase 4 — Install & handoff
- [ ] `claude plugin marketplace add ~/dream-rsi` + install; verify `/dream-rsi:help` appears
- [ ] README quickstart; save Honcho conclusions; memory note
