# Architecture

```
┌───────────────────────────── Claude Code session (orchestrator / team lead) ─────────────────────────────┐
│  /dream-rsi:run  ──►  loop { r = `dreamrsi step` ; act(r) }                                              │
│        │                        │                                                                        │
│        │        ┌───────────────┴──────────────────────────────────────┐                                 │
│        │        │  action=spawn_discovery (batch of ≤W cells)          │  action=spawn_developer          │
│        │        ▼                                                      ▼                                 │
│   Agent×W (background, one message)                         Agent (policy-developer)                     │
│   dream-rsi:discovery-agent  ← PROMPT.md (B.1)              ← PROMPT.md (B.2 + feedback.md)              │
│   writes proposal.md + <eval_program> in node dir           writes dreams/iter/vK/policy.py              │
│        │                                                      │                                          │
│  Stop hook: run active? → block + "continue with next step" ; SessionStart/PreCompact: inject status      │
└──────────┼──────────────────────────────────────────────────────┼────────────────────────────────────────┘
           ▼                                                      ▼
┌──────────────────────── dreamrsi (stdlib Python, no LLM calls) ────────────────────────┐
│ cli.py ─ step() state machine (state.py)                                              │
│   explore: rollout.py ── online stepper ── policy_runner.py (sandboxed subprocess)     │
│            evaluate.py (runs task.evaluate w/ timeout) → tree.py (record node)         │
│   dream:   dream.py ── replay.py (frozen worlds) ── scoring.py (Eq.1, sweep, pareto)   │
│            feedback.py (renders trajectories/sweep → feedback.md, PROMPT.md)           │
│            select() → policies/policy.py                                              │
│ question.py: Question facade (observed/legal/probe) shared by online + replay          │
│ policy_api.py: LLMDesignedMethod, SimResult, GridPlan, GridPlanningContext, helpers    │
│ ast_gate.py: static allowlist for model-written policy code                            │
│ engines/: mock.py, headless.py (claude -p) — for `dreamrsi run` outside a session      │
│ report.py, log.py                                                                     │
│ memory.py: recall (Honcho conclusions + LLM Wiki search + Cognee chunks) in PROMPT.md   │
│ memory_record.py: lessons.json harvest -> Honcho messages/conclusions + wiki page sync │
│ memory_cognee.py + cognee_runner.py: Cognee via a detached venv subprocess (no server)  │
└────────────────────────────────────────────────────────────────────────────────────────┘
           ▲ files only ▼                   │ HTTP / subprocess, fail-open ▼
.dream-rsi/{task.json, policies/, runs/iter_N/{tree.json, attempts/…}, dreams/iter_N/…, state.json,
            cognee_ingest.lock, cognee_ingest/<ts>/materials/…}
          Honcho (local, workspace/session resolved) · LLM Wiki (local app) · Cognee (cognee-mcp venv)
```

## Memory layer (continual learning across runs/projects)

`memory.py` (recall) and `memory_record.py` (record) talk HTTP to Honcho and LLM Wiki;
`memory_cognee.py` talks to Cognee as a **subprocess** of the cognee-mcp venv's interpreter running
the standalone `cognee_runner.py` (no HTTP server, never imported into dream-rsi). All three are
wired in the same two places:

1. **Recall, at prompt render.** `rollout.render_exploration_prompt` and `dream.render_developer_prompt`
   call `memory.render_recall_section` and substitute it into the `$memory_recall` placeholder in
   `prompts/exploration.md` / `prompts/policy_development.md`. Bounded (`memory.recall.max_chars`),
   labelled as background, never blocks or changes the deterministic step state machine.
2. **Record, from the existing event log.** `cli._logger`'s `log()` closure — the same one `rollout.py`
   and `dream.py` already call for `round_recorded`/`revision_accepted`/`iteration_frozen`/`run_done` —
   also calls `memory_record.MemoryContext.on_event`, which re-reads the attempt/version dirs it needs
   (`lessons.json`, `proposal.md`) from the already-written run directory. Neither `rollout.py` nor
   `dream.py` imports the memory layer directly.

Both halves are fail-open: any network/subprocess/parse error is caught, one `memory_warning` line
is appended to `log.jsonl`, and the loop continues exactly as if memory were disabled. Cognee's graph
DB is **single-writer**: a search made while an add+cognify ingest is running fails with a lock error,
which recall treats as a normal skip; writes therefore run detached and only at `end_of_run` by
default (never `per_iteration`, which would lock the graph while the next iteration's discovery
agents are trying to recall), guarded by `.dream-rsi/cognee_ingest.lock` so two ingests never overlap.
`dreamrsi memory check`/`recall`/`ingest` and `DREAMRSI_NO_MEMORY=1` are described in the README's
"Memory" section.

## Sequence: one outer iteration

1. `step` → phase `explore`, no `runs/iter_t` → create it; call `plan_grid` (sandboxed) with
   history manifests → `tree.json` with grid; state.substep=`round`.
2. `step` → run online stepper: `solve()` replays executed rounds, emits `pending_batch.json`
   → materialize node dirs (copy parent/baseline workspace, render PROMPT.md, with `$memory_recall`
   filled by `memory.render_recall_section`) → return `spawn_discovery`.
3. Claude spawns W agents (background, one message) and waits; each may write `lessons.json`
   alongside its artifact.
4. `step` → detects `pending_batch.json`; evaluates each cell (`AGENT_DONE` present or not: missing
   artifact ⇒ `no_artifact`), records nodes (round k) — `log("round_recorded", ...)` fans out to
   `memory_record.MemoryContext` (harvests `lessons.json`, posts an attempt message) — deletes
   pending → back to 2. Ends when stepper exits normally (empty batch / K1) → finalize: freeze
   `tree.json`, write manifest, append world to pool; phase=`dream` —
   `log("iteration_frozen", ...)` posts an iteration summary, distills lessons into Honcho
   conclusions (deduped), and syncs the run's LLM Wiki page.
5. `step` → dream start: copy incumbent to `dreams/iter_t/v0/policy.py`; replay v0 over all
   worlds; write feedback; render `v1/PROMPT.md` (also with `$memory_recall` + a `$lessons_file`
   path); return `spawn_developer`.
6. Claude spawns policy-developer; it writes `v1/policy.py` and optionally `v1/lessons.json`.
7. `step` → AST-gate + replay v1 (+ sweep); feedback; `log("revision_accepted", ...)` harvests the
   accepted version's `lessons.json`; if `m+1 < M` render next prompt → 6; else select →
   `selection.json`, copy winner to `policies/policy.py`, history; iteration += 1; phase=`explore`
   (or `done`, which also syncs the final wiki page, if `completed == target`).

## Hook flow (self-continuation)
Claude ends its turn → Stop hook → `loop.local.json` matches session? → `dreamrsi step --dry
--format prompt` → `{"decision":"block","reason":"<protocol reminder + next action>"}` → Claude
continues. Fail-open on any error.

## Engines
| engine | discovery agent | developer | where |
|---|---|---|---|
| subagents (default) | Agent tool, `dream-rsi:discovery-agent`, background | Agent tool | in-session |
| teammates | named teammates `dream-worker-<b>` (agent teams on), re-messaged per round | Agent tool | in-session |
| workflow | `workflows/dream-rsi-rollout.js` (`parallel` per round) | in-session | in-session, user opt-in |
| headless | `claude -p` subprocess per attempt (`engines/headless.py`) | `claude -p` | `dreamrsi run` |
| mock | scripted deterministic writer (`engines/mock.py`) | scripted candidate list | tests / selftest |
