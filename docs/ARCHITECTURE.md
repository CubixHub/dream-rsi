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
└────────────────────────────────────────────────────────────────────────────────────────┘
           ▲ files only ▼
.dream-rsi/{task.json, policies/, runs/iter_N/{tree.json, attempts/…}, dreams/iter_N/…, state.json}
```

## Sequence: one outer iteration

1. `step` → phase `explore`, no `runs/iter_t` → create it; call `plan_grid` (sandboxed) with
   history manifests → `tree.json` with grid; state.substep=`round`.
2. `step` → run online stepper: `solve()` replays executed rounds, emits `pending_batch.json`
   → materialize node dirs (copy parent/baseline workspace, render PROMPT.md) → return
   `spawn_discovery`.
3. Claude spawns W agents (background, one message) and waits.
4. `step` → detects `pending_batch.json`; evaluates each cell (`AGENT_DONE` present or not: missing
   artifact ⇒ `no_artifact`), records nodes (round k), deletes pending → back to 2.
   Ends when stepper exits normally (empty batch / K1) → finalize: freeze `tree.json`, write
   manifest, append world to pool; phase=`dream`.
5. `step` → dream start: copy incumbent to `dreams/iter_t/v0/policy.py`; replay v0 over all
   worlds; write feedback; render `v1/PROMPT.md`; return `spawn_developer`.
6. Claude spawns policy-developer; it writes `v1/policy.py`.
7. `step` → AST-gate + replay v1 (+ sweep); feedback; if `m+1 < M` render next prompt → 6; else
   select → `selection.json`, copy winner to `policies/policy.py`, history; iteration += 1;
   phase=`explore` (or `done` if `completed == target`).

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
