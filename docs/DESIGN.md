# Dream-RSI for Claude Code — Design

Status: v1 design (2026-09-20). Source of truth for *what* we build and *why*.
The normative contract is in [SPEC.md](SPEC.md); component layout in [ARCHITECTURE.md](ARCHITECTURE.md);
the build plan in [TASKS.md](TASKS.md).

## 1. What Dream-RSI is (from the paper, arXiv:2609.14858)

Dream-RSI (Zheng et al., Google / DeepMind / UMD / UVA, Sep 2026) is a **meta-level recursive
self-improvement loop for exploration**. The coding agent that writes candidate solutions is never
retrained. The only thing that improves is a small piece of **executable exploration-policy code**
that decides, each decision round, *which workspaces to continue*, *how many attempts to run in
parallel*, and *when to stop*.

Three stages, repeated per outer iteration `t`:

1. **Online Explore** — policy `π_t` drives a fixed *discovery agent* + fixed *evaluator*, growing a
   **discovery tree** `T_t`. Each non-root node is one generation–evaluation attempt: parent
   workspace → new artifact → evaluator diagnostics → score `s_v`.
2. **Construct Replay Simulator** — `T_t` is frozen and appended to history `H_t = {T_1..T_t}`.
   A frozen tree is a *world*: any alternative policy can traverse it by revealing recorded nodes in
   any order / batching, at zero execution cost.
3. **Dreaming-based Policy Improvement** — `M` policy versions `π_t^0..π_t^{M-1}` (v0 = incumbent)
   are each replayed over every world and scored with Equation 1; a fixed LLM
   *policy-development agent* rewrites the code from the replay feedback between versions; the
   argmax (incumbent included, so never worse on replay) becomes `π_{t+1}`.

Equation 1 (replay score of policy `m` on world `i`):

```
V_i^m = max_{v revealed} s_v  −  β1 · N_i^m  +  β2 · N_i^m / max(1, k_i^m)
        quality                 execution cost   parallelism bonus
V^m    = mean_i V_i^m ;   π_{t+1} = argmax_m V^m
```

`N` = revealed non-root nodes, `k` = completed decision rounds. Replay reveal rule (§3): selecting
the root reveals the earliest-created unrevealed child of the root (opens a new branch); selecting
a non-root leaf reveals its unique recorded child if one exists; otherwise nothing is revealed.
Prefix-observability is a hard constraint: a policy may only use what it has revealed.

Key empirical findings that shape the design:

* §5.1 — Turning history into explicit *semantic guidance* in the prompt **underperforms** using
  history as an interactive replay simulator. So the default is *no* direction guidance; the
  discovery agent reads raw history itself (Appendix B.1).
* §5.2 — The learned policy adapts effort: conserves compute while improving, widens when plateaued.
* Appendix B.2 reveals the real implementation detail: the policy is a Python class
  `OptimalPolicy(LLMDesignedMethod).solve(question, budget=None)` over a *branch × attempt grid*,
  reads one scalar `beta` knob, must implement `plan_grid(context) -> GridPlan(branch_count,
  refine_count, reason)`, and the developer agent gets a **beta sweep** (`pareto.reward =
  pareto.auc − λ·parallel_penalty`) plus per-round execution traces as feedback.

The authors' code is unreleased (repo = paper + assets). Two independent implementations exist
(`Harkit2004/dream-rsi-skill`, `xxxxkkkqq/dream-loop`); both are standalone Python harnesses that
call an LLM API themselves. Neither is a Claude Code plugin, neither uses Claude Code's agents,
hooks, teams, or loop machinery. Community discussion (HN, VentureBeat, CellCog) agrees on the
mechanism and on the open gaps: β1/β2 values, exact stopping rule, `M` in practice, tie-breaking.

## 2. Goal

A **native Claude Code plugin** (`dream-rsi`) that runs the full Dream-RSI loop *inside any Claude
Code session*, using Claude Code's own primitives instead of a bespoke LLM harness:

| Dream-RSI component | Claude Code primitive |
|---|---|
| Orchestration layer (exploration explicit & programmable) | Plugin CLI `dreamrsi` (stdlib Python) driven from the main session; state on disk under `.dream-rsi/` |
| Discovery agent (Gemini CLI in the paper) | Plugin subagent `dream-rsi:discovery-agent`, spawned `W` at a time via the Agent tool (background, one message), or as named **teammates** when agent teams are on, or `claude -p` headless workers |
| Evaluator | User-supplied command declared in `task.json`; run by the CLI with a timeout; writes `eval/score.json` |
| Exploration policy | `policy.py` — executable Python implementing the paper's `OptimalPolicy.solve(question, budget)` + `plan_grid` API, run in a sandboxed subprocess |
| Replay simulator | `dreamrsi` replay engine (deterministic, prefix-observable, zero LLM calls) |
| Policy-development agent | Plugin subagent `dream-rsi:policy-developer` fed the paper's B.2 prompt + replay feedback; `M` sequential revisions (optionally `n` parallel candidates per revision) |
| "Keep going until the loop is done" | `Stop` hook (Ralph-loop pattern) that blocks stopping while a run is active and re-injects the next deterministic step; `/loop`-compatible; `PreCompact`/`SessionStart` hooks re-inject state |
| Whole-rollout fan-out as a Workflow | `workflows/dream-rsi-rollout.js` for users who opt into the Workflow tool |

Non-goals: retraining models; GPU/kernel benchmarks (the paper's tasks are reproducible via the
evaluator interface, not bundled); a GUI.

## 3. Core design decisions

### D1. The main session is the orchestrator; Python does everything that is not LLM work
`dreamrsi step` is the single entry point. It advances all deterministic work (evaluate finished
attempts, record nodes, finalize rounds, replay & score, select, advance the iteration) and then
returns exactly one **LLM action** for Claude to perform:

```
{"action": "spawn_discovery", "batch": [{cell, node_dir, prompt_file}, ...]}
{"action": "spawn_developer", "version": "v2", "prompt_file": ..., "output_file": ...}
{"action": "done" | "error", ...}
```

This makes the in-session protocol trivial (`loop { step; do action; }`), idempotent, and
resumable after crashes, compaction, or session restarts. It is also what the Stop hook feeds
back, so the loop is self-continuing without any model-side bookkeeping.

### D2. One policy code path for online and replay ("shared decision interface", §3)
The policy's `solve()` is a loop over `question.probe_batch(cells)`. In replay, `probe_batch`
reveals recorded cells. Online, the CLI runs `solve()` against the *partially built* tree as an
**online stepper**: rounds already executed are replayed (and checked to match the recorded batch,
proving determinism), and the first batch needing unexecuted cells is written to
`pending_batch.json`, after which the policy process exits. Claude spawns the discovery agents for
that batch, the evaluator scores them, the nodes are recorded, and `step` re-runs `solve()`. A
prefix-only deterministic policy reproduces its own decisions, so this is exact.

### D3. Grid formulation, as in Appendix B.2
The environment is a `branch × attempt` grid. Cell `b03a02` = branch 3, attempt 2. Attempt 0 of
a branch is its *root cell* (selecting it opens the branch from the baseline workspace); attempt
`k+1` refines attempt `k` (the agent resumes the parent's workspace). `legal_roots` = unopened
branches; `legal_actions` = legal roots ∪ the next cell of each opened, non-exhausted branch. This
is exactly the §3 tree (root `r` with one child per branch, each branch a chain) with the reveal
rule made explicit and `plan_grid` giving the hard bound.

### D4. Selection by Equation 1; beta sweep as developer feedback
`V^m` is Equation 1 averaged over all worlds at the policy's baked-in default beta, tie → incumbent
(`V^{m*} ≥ V^0` holds by construction). The B.2 beta sweep (attainment/probes/rounds curve, AUC,
parallel penalty) is computed for every version and given to the developer agent as feedback, and
`selection.metric: "pareto"` switches selection to the sweep-based reward for users who want the
appendix behaviour. β1, β2 are config with documented defaults (`0.01`, `0.005`, scores expected
O(1)); a `score_scale` option normalizes.

### D5. Prompts are the paper's prompts
`prompts/exploration.md` is Listing 1 (B.1) verbatim with `$node_dir/$history_dir/$baseline_dir/
$eval_program/$problem_file/$direction_guidance` substituted by the CLI. `prompts/policy_development.md`
is Listing 2 (B.2) adapted only where the paper's private `see.policy.api` module is replaced by
`dream_rsi.policy_api` (same names: `LLMDesignedMethod, SimResult, _budget_done, _record_curve,
finalize_result, GridPlan, GridPlanningContext`). `direction_guidance` defaults to empty (§5.1).

### D6. Safety: model-written code never runs in the harness process
Policies run in `python3 -I` subprocesses with wall/CPU/memory limits, a minimal environment, an
empty cwd, and an AST allowlist (stdlib subset, no `random`, `os`, `subprocess`, `socket`,
`open`, `importlib`, `sys`, dunder access). Any violation, crash, timeout, illegal batch, or
attempt to reveal nodes outside `legal_actions` disqualifies the version (`V = None`), never the
run. Evaluators are user code and run with a timeout under the user's own responsibility
(documented).

### D7. Native "keep going" via hooks, not a bespoke daemon
`/dream-rsi:run` writes `.dream-rsi/loop.local.json` `{session_id, target_iterations}`. The plugin's
`Stop` hook (only for that session) calls `dreamrsi step --dry` and, if the run is not complete,
returns `{"decision":"block","reason":"<next action>"}`. `SessionStart` and `PreCompact` inject a
one-paragraph state summary so a resumed or compacted session continues correctly. `/dream-rsi:cancel`
removes the marker. This mirrors the official `ralph-loop` plugin and composes with `/loop`.

### D8. Parallelism = Claude Code parallelism
All `W` discovery agents of a batch are spawned in one message with `run_in_background: true`.
Engine options: `subagents` (default; fresh subagent per attempt — matches the paper, where context
comes from the filesystem history, not agent memory), `teammates` (persistent named workers, one per
branch, re-messaged per round; requires agent teams enabled), `headless` (`claude -p` from Python,
for fully scripted runs), `mock` (deterministic scripted agent for tests/CI). The developer stage can
fan out `candidates_per_revision` parallel developer agents that all receive the same feedback;
the best becomes `v_{m+1}` (extension; default 1 = paper).

### D9. Model routing
Per the user's global routing: main session orchestrates; discovery agents default `sonnet`;
policy developer default `sonnet` (configurable, e.g. `opus` when the user allows). No model is
hard-coded in agent bodies; `task.json` decides.

### D10. Memory integration is deep but still off the critical path
The run directory remains the ground truth; `memory.py`/`memory_record.py`/`memory_cognee.py` (1.5.0)
make every run a continual learner across runs and projects by recalling Honcho conclusions + LLM
Wiki pages + Cognee source-chunk search into discovery/policy-developer prompts, and recording
harvested `lessons.json` back as Honcho messages/conclusions, a per-run wiki page, and a detached
Cognee ingest (ARCHITECTURE.md "Memory layer"). Honcho/LLM Wiki calls are stdlib HTTP with a short
timeout; Cognee has no server and is driven as a subprocess of the cognee-mcp venv's interpreter
(`cognee_runner.py`, never imported) with a hard timeout — same fail-open contract either way: a
failure degrades to a no-op and one `log.jsonl` warning, never an exception. The step state machine,
replay, scoring and selection never read or depend on memory state. Cognee's graph DB is
single-writer, so writes are detached and default to `end_of_run` only, guarded by a lock file.
`DREAMRSI_NO_MEMORY=1` hard-disables all three (used by the test suites, which point Cognee's
venv/runner config at a local fake script rather than ever invoking the real venv); the separate,
pre-existing `memory.honcho` milestone logger (D7-adjacent, minimal, off by default) is unchanged.

## 4. Deviations and PAPER-GAPs (marked `PAPER-GAP:` in code)

1. β1/β2 values and score normalization — configurable, defaults documented.
2. `M` (revisions) default 3 (paper silent; dream-loop uses 3).
3. Stopping: online rollout ends on empty batch or `K1` rounds; replay on empty batch, `K2`
   rounds, or all revealed (§3). Grid bounds from `plan_grid` are additionally enforced.
4. Tie-break: incumbent wins ties (guarantees no regression on replay).
5. Workspace snapshot = copy of parent node dir (files), not a full filesystem image.
6. Developer feedback format: our rendering of trajectories/scores/sweep (paper shows only the
   prompt, not the feedback files).
7. `candidates_per_revision > 1` is an extension, off by default.
