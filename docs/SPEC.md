# Dream-RSI Plugin — Specification (normative)

Version 1.0.0. Words **MUST/SHOULD/MAY** are normative. Section numbers are referenced from code.

## S1. Plugin layout

```
plugins/dream-rsi/
├── .claude-plugin/plugin.json
├── commands/   init.md run.md explore.md dream.md step.md status.md report.md cancel.md help.md
├── agents/     discovery-agent.md  policy-developer.md
├── skills/     dream-rsi/SKILL.md (+ references/method.md, policy-api.md, operator-protocol.md)
├── hooks/      hooks.json  scripts/{session-start.sh, stop-hook.sh, pre-compact.sh}
├── bin/        dreamrsi                       (added to Bash PATH by Claude Code)
├── scripts/    dream_rsi/  (python package)   + run_tests.sh
├── templates/  policy_baseline.py  task.json  evaluate_template.py  problem_template.md
├── examples/   toy-task/  (problem, evaluator, baseline) — used by the self-test
├── workflows/  dream-rsi-rollout.js
└── tests/      test_*.py (unittest, no network)
```

Repo root carries `.claude-plugin/marketplace.json` so the repo installs as a local marketplace:
`claude plugin marketplace add ~/dream-rsi && claude plugin install dream-rsi@dream-rsi`.

## S2. Run directory (`<project>/.dream-rsi/`)

```
.dream-rsi/
  task.json                    S3 config
  problem.md                   task statement given to the discovery agent
  evaluate.*                   user's evaluator (any executable), referenced by task.json
  baseline/                    attempt-shaped dir: <eval_program>, proposal.md, eval/score.json
  policies/
    policy.py                  incumbent π_t (starts as templates/policy_baseline.py)
    history/iter_0001_v0.py …  every deployed/candidate version, immutable
  runs/iter_NNNN/              one online rollout = one world
    tree.json                  S4 DiscoveryTree (frozen after finalize)
    rollout_state.json         rounds executed, batches, cost, status
    pending_batch.json         present only while a batch awaits agents/eval
    attempts/bBBaAA/           node workspace: PROMPT.md, proposal.md, <eval_program>, eval/score.json, eval/stdout.txt, error.txt
    live_cycle_manifest.json   S8 (written at finalize)
  dreams/iter_NNNN/            offline phase for H_t
    v0/ policy.py replay/<world>.json feedback.md beta_sweep.json policy_execution_traces.jsonl score.json
    v1/ PROMPT.md (rendered B.2)  policy.py (agent output)  … same files once evaluated
    selection.json
  state.json                   S9 run state machine
  loop.local.json              S10 active-loop marker (session scoped; gitignored)
  log.jsonl                    append-only event log
```

## S3. `task.json`

```jsonc
{
  "name": "lasso-path",
  "problem_file": "problem.md",
  "eval_program": "solution.py",            // artifact the discovery agent must write in its node dir
  "evaluate": "python3 evaluate.py {node_dir}", // run with cwd=.dream-rsi; must write {node_dir}/eval/score.json or print JSON
  "eval_timeout_sec": 300,
  "score_direction": "max",                 // "max" | "min" — canonical s_v is larger-is-better
  "score_scale": 1.0,                       // s_v_canonical = raw*scale (or -raw*scale for "min")
  "baseline_dir": "baseline",
  "workers": 4,                             // W
  "rounds_k1": 8,                           // K1 online decision rounds
  "replay_rounds_k2": 8,                    // K2
  "revisions_m": 3,                         // M policy versions per dream (incl. v0)
  "candidates_per_revision": 1,             // extension: parallel developer agents per revision
  "beta1": 0.01, "beta2": 0.005,            // Eq. 1
  "beta_sweep": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
  "pareto_lambda": 0.5,
  "selection": {"metric": "eq1"},           // "eq1" | "pareto"
  "grid": {"hard_max_branch_count": 8, "hard_max_refine_count": 8},
  "policy_config": {},                      // passed to OptimalPolicy(config)
  "policy_limits": {"wall_sec": 30, "cpu_sec": 20, "mem_mb": 512},
  "agent": {"engine": "subagents", "model": "sonnet", "developer_model": "sonnet"},
  "directions": [],                         // optional per-branch direction hints; default none (§5.1)
  "history_dirs": []                        // extra read-only dirs exposed as $history_dir
}
```
Unknown keys are ignored; missing keys take the defaults above. `dreamrsi init` writes this file.

## S4. Discovery tree

`tree.json`:
```jsonc
{"schema": 1, "iteration": 3, "grid": {"branch_count": 6, "refine_count": 5, "reason": "..."},
 "nodes": [ {"id": "b00a00", "branch": 0, "attempt": 0, "parent_id": null,   // root cell: parent is baseline
             "seq": 0, "round": 1, "created_at": "...",
             "score": 1.23, "raw_score": 812.0, "valid": true, "evaluated": true,
             "fail_class": "ok", "error": null, "metrics": {}, "tags": [],
             "artifact_hash": "sha256:…", "agent_calls": 1, "cost": {"tokens": 0, "usd": 0}}, … ]}
```
Rules: `id = f"b{branch:02d}a{attempt:02d}"`; `parent_id` of attempt `k>0` is attempt `k-1` of the
same branch; `seq` is creation order (used by the replay reveal rule); a branch is a chain (no
merges). `score` is canonical (S3 direction/scale applied); `null` when not evaluated.
`fail_class ∈ {ok, no_artifact, compile, runtime, timeout, invalid, env}`.

## S5. Question API (what the policy sees) — mirrors paper B.2

```python
question.reset()
question.observed()          -> dict[str, Observation]   # revealed prefix only
question.legal_actions()     -> list[str]                # legal roots + one frontier per opened branch
question.legal_roots()       -> list[str]                # unopened branches' attempt-0 cells
question.opened_branches()   -> list[int]
question.meta(cell_id)       -> CellMeta(.branch .attempt .parent_id .seq .tags .remaining_depth)
question.probe_batch(cells, on_reveal=None) -> list[Observation]
question.baseline_score      -> float | None
question.max_parallelism     -> int (W)
question.round_limit         -> int ; question.rounds_used -> int
question.best_so_far / question.budget_spent   # bookkeeping only (B.2 says: do not decide on them)
Observation: branch, attempt, score, evaluated, valid, fail_class, error, delta_vs_baseline,
             delta_vs_parent, n_valid, n_total, cell_id, parent_id
```
Helpers exported by `dream_rsi.observation_signal`: `branch_promising(obs_list)`,
`branch_failed_hard(obs)`, `probe_improved_vs_parent(obs)`, `probe_improved_vs_baseline(obs)`.

Batch legality (B.2): all cells legal *before* the call, no duplicates, `≤ max_parallelism`, never a
parent and its child together (impossible by construction since only frontiers are legal). An
illegal batch raises `IllegalBatch`; in replay this disqualifies the version.

Replay reveal: a root cell reveals attempt 0 of that branch if recorded; a frontier reveals the
recorded next attempt if it exists; otherwise the cell reveals nothing and the branch becomes
*exhausted* (removed from `legal_actions`). A batch that reveals nothing still counts as a round.
Termination: empty batch, `K2` rounds, or all recorded nodes revealed.

Online stepper: identical API; a batch containing unrecorded cells is written to
`pending_batch.json` and the process exits with code 3 (`NEED_EXECUTION`). Online legality also
requires `attempt ≤ grid.refine_count` and `branch < grid.branch_count`.

## S6. Policy module contract (paper B.2 "Hard constraints")

```python
from dream_rsi.policy_api import (LLMDesignedMethod, SimResult, _budget_done, _record_curve,
                                  finalize_result, GridPlan, GridPlanningContext)
NAME = "OptimalPolicy"
class OptimalPolicy(LLMDesignedMethod):
    def __init__(self, config=None):
        super().__init__(config); self.beta = float(self.config.get("beta", 0.6))
    def plan_grid(self, context: GridPlanningContext) -> GridPlan: ...
    def solve(self, question, budget=None) -> SimResult: ...
```
* Exactly one scalar knob `beta` read in `__init__`; MUST NOT change within `solve`.
* `plan_grid` MUST return a `GridPlan` on every path; runner validates
  `1 ≤ branch_count ≤ hard_max_branch_count`, `0 ≤ refine_count ≤ hard_max_refine_count`.
* Imports allowed: `dream_rsi.policy_api`, `dream_rsi.observation_signal`, and stdlib
  `math, statistics, collections, itertools, functools, heapq, bisect, dataclasses, typing, enum,
  operator, fractions, decimal`. Everything else (incl. `random`, `os`, `sys`, `open`, `__import__`,
  `getattr` with string literals of dunder names, `exec/eval`) is rejected by the AST gate.
* Determinism: same world + same policy + same config ⇒ byte-identical trajectory.
* Must always terminate: `while not _budget_done(question, budget)` and `break` on empty batch.

## S7. Scoring

Equation 1 per world; `V^m = mean` over worlds; disqualified world ⇒ `V^m = None`.
Beta sweep: for each beta in `beta_sweep`, replay with `config={"beta": b}` on every world; record
`(attainment_norm, probes, rounds, effective_sequential_rounds = Σ ceil(|batch|/W))`.
`attainment_norm = (max_s − baseline) / (best_in_world − baseline)` clipped to [0,1] (1 if
best==baseline). `pareto.auc` = area under the step curve of best-attainment-so-far vs. cumulative
probes normalized by world size, averaged over worlds. `parallel_penalty = mean(effective_sequential_rounds /
max(1, probes))`. `pareto.reward = auc − pareto_lambda · parallel_penalty`.

## S8. Live cycle manifest (per rollout, feeds `plan_grid` history)
`{"iteration", "policy_version", "beta", "planned_grid", "effective_grid", "opened_branches",
 "max_depth", "probes", "rounds", "best_score", "baseline_score", "agent_calls", "wall_sec"}`.
`GridPlanningContext.history` is the list of these for earlier iterations (prefix-safe).

## S9. Run state machine (`state.json`)

```
phase: idle → explore(iter t: round loop) → dream(iter t: v0..vM-1) → select → explore(t+1) …
{"schema":1,"iteration":1,"phase":"explore","substep":"await_agents"|"evaluate"|"round"|"finalize"
 |"dream_eval"|"await_developer"|"select"|"done","target_iterations":3,"completed_iterations":0,
 "current_version":"v1","started_at":…,"updated_at":…,"last_error":null}
```
`dreamrsi step` is idempotent: it re-derives the next action from files, never from memory.
Non-dry steps hold `.dream-rsi/LOCK` (O_EXCL, pid-liveness + TTL); a concurrent step returns
`{"action":"busy"}`. Evaluation of finished attempts is parallel (`eval_parallelism`, default W) and
idempotent (a cell with a current `eval/score.json` for the same artifact hash is not re-evaluated).
With `--async` (the MCP default) a step that needs evaluation starts a detached
`dreamrsi evaluate --pending --worker-mode` process (`runs/iter_t/evaluating.lock`, `eval_progress.json`,
`eval_worker.log`) and returns `{"action":"evaluating","done":k,"total":n,"retry_after_sec":30}`; later
steps report progress until the evaluator exits, then record the round.

## S10. Loop marker & hooks

`loop.local.json = {"session_id": "...", "target_iterations": N, "started_at": ...}`.
* **Stop hook**: read stdin JSON; if marker absent or `session_id` mismatch → exit 0. If
  `stop_hook_active` is true and `state.phase == done` → remove marker, exit 0. Else run
  `dreamrsi step --dry --format prompt`; if it yields an action → print
  `{"decision":"block","reason":<prompt>,"systemMessage":"🌙 Dream-RSI iter t/N — <action>"}`.
  Any CLI failure → print error to stderr, remove marker, exit 0 (fail open; never trap the user).
* **SessionStart / PreCompact**: if `.dream-rsi/state.json` exists → `additionalContext` with the
  status paragraph from `dreamrsi status --brief`.
* Hooks MUST finish in < 10 s and MUST NOT call an LLM.

## S11. CLI (`bin/dreamrsi` → `python3 -m dream_rsi`)

```
dreamrsi init  [--name N] [--eval-program F] [--evaluate CMD] [--workers W] [--rounds K1] [--revisions M] [--from-example toy]
dreamrsi step  [--dry] [--async] [--force] [--format json|prompt]   # advance; emit next LLM action (--async never blocks on evaluation)
dreamrsi evaluate [cells...] [--pending] [--parallelism N] [--detach]  # parallel, idempotent evaluation of finished attempts
dreamrsi run   --iterations N --engine headless|mock [--model M]   # full loop without Claude session (headless/mock engines)
dreamrsi explore next-batch | record <cell> | evaluate [--all] | finalize
dreamrsi dream  start | accept <version> [--candidate FILE] | select
dreamrsi replay --policy FILE --world runs/iter_0001 [--beta B]   # debug: one replay
dreamrsi status [--brief] | report [--markdown] | cancel | selftest
dreamrsi loop start --iterations N --session-id S | loop stop
```
Exit codes: 0 ok, 1 usage/config error, 2 runtime error, 3 NEED_EXECUTION (internal), 4 disqualified.

## S12. Commands (slash)

| Command | Behaviour |
|---|---|
| `/dream-rsi:init [args]` | Scaffold `.dream-rsi/` (interactive questions if no evaluator given); can seed from `examples/toy-task`. |
| `/dream-rsi:run [--iterations N] [--engine subagents\|teammates] [--workflow]` | Start loop marker, then follow the operator protocol until `done`. |
| `/dream-rsi:explore` | One online rollout (iteration t) only. |
| `/dream-rsi:dream` | Offline phase for the current history only. |
| `/dream-rsi:step` | Perform exactly one `step` action (manual mode). |
| `/dream-rsi:status`, `/dream-rsi:report`, `/dream-rsi:cancel`, `/dream-rsi:help` | as named |

Operator protocol (in `run.md` and the skill): `loop: r = dreamrsi step; if spawn_discovery → spawn
ALL batch agents in ONE message (background, model from task.json), wait for all, repeat; if
spawn_developer → spawn policy-developer(s), wait, repeat; if done → print report, stop`.

## S13. Agents

* `discovery-agent` — body = B.1 prompt + operating rules; tools `Read, Write, Edit, Bash, Glob, Grep`;
  `model: sonnet`; MUST write only `$node_dir/proposal.md` and `$node_dir/$eval_program`; MUST NOT
  run kill/pkill; MAY run the evaluator locally for a smoke test but the harness's evaluation is
  authoritative; MUST end by writing `$node_dir/AGENT_DONE`.
* `policy-developer` — body = B.2 prompt framing; tools `Read, Write, Glob, Grep, Bash(dreamrsi replay*)`;
  writes the complete module to `$output_file` and nothing else; MAY dry-run `dreamrsi replay` on
  worlds to check its candidate before finishing.

## S14. Acceptance criteria

1. `dreamrsi selftest` runs 2 iterations of the toy task with the mock engine, W=3, K1=3, M=2,
   in < 60 s, producing 2 worlds, a dream with ≥2 versions, a selection, and a report; the
   selected policy's `V` ≥ incumbent's `V` on the same history.
2. Unit tests cover: tree persistence, reveal rule, legality, determinism (byte-identical
   trajectories), Eq. 1, beta sweep, AST gate rejections, online stepper resume (kill between
   rounds and resume gives identical batches), selection tie-break, state machine idempotence.
3. `claude plugin validate plugins/dream-rsi` passes; hooks scripts pass a stdin JSON test.
4. A real in-session run with the `subagents` engine (W=2, K1=2, M=2) completes one full iteration
   plus a dream and a selection on the toy task.
