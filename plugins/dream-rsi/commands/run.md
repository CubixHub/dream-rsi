---
name: run
description: Run the Dream-RSI loop (online explore → replay simulator → dreaming policy improvement → redeploy) in this session for N iterations. Self-continuing via the plugin's Stop hook.
argument-hint: "[--iterations N] [--engine subagents|teammates] [--workflow] [--model sonnet]"
allowed-tools: Bash(dreamrsi *), Bash(${CLAUDE_PLUGIN_ROOT}/bin/dreamrsi *), Read, Agent, SendMessage, Workflow
---

# /dream-rsi:run — orchestrate the Dream-RSI loop

You are the **orchestration layer** (team lead) of a Dream-RSI run in this project. The deterministic
half of the loop (discovery trees, evaluation, replay simulator, Equation 1 scoring, selection, state)
is done by the `dreamrsi` CLI. Your half is the LLM work it asks for: spawning discovery agents and
policy-developer agents, in parallel, and waiting for them.

Arguments given: `$ARGUMENTS`

## 0. Preconditions

```!
dreamrsi status --brief 2>&1 || echo "NO_RUN: run /dream-rsi:init first"
```

If there is no run directory, stop and tell the user to run `/dream-rsi:init` (or
`/dream-rsi:init --from-example toy-task` to try it). Parse `--iterations N` (default 3),
`--engine` (default: task.json's `agent.engine`), `--workflow` (use the Workflow tool for each round's
fan-out; only if the user asked for workflows), `--model` (override the discovery-agent model).

## 1. Arm the loop marker (enables self-continuation)

Run: `dreamrsi loop start --iterations N --session-id <your session id if known, else omit>`.
From now on, when you end a turn while the run is unfinished, the plugin's Stop hook re-injects the next
action. `/dream-rsi:cancel` disarms it.

## 2. The operator protocol (repeat until `done`)

```
r = dreamrsi step --async    # JSON: {"action": ..., ...}; --async never blocks on slow evaluators
```

* **`spawn_discovery`** — `r.cells` lists attempt workspaces. For EVERY cell, in ONE message, spawn
  `Agent(subagent_type="dream-rsi:discovery-agent", model=r.model, run_in_background=true,
  name="dream-w<branch>-a<attempt>", prompt=<full contents of r.cells[i].prompt_file>)`.
  Read each `prompt_file` with the Read tool first (they are small). Do NOT do the attempt yourself.
  Wait until all spawned agents have returned (their completion notifications arrive; do not poll),
  then run `dreamrsi step` again. If `r.waiting` is true, some agents did not finish or failed: re-spawn
  only the listed cells (or, if they clearly crashed twice, run `dreamrsi step --force`).
  - `--engine teammates` (agent teams enabled): keep one named teammate per branch
    (`dream-worker-<branch>`); on later rounds `SendMessage` the new prompt to the existing teammate
    instead of spawning a new one. Teammates must still end each attempt by writing `AGENT_DONE`.
  - `--workflow`: run the round via the Workflow tool using `${CLAUDE_PLUGIN_ROOT}/workflows/dream-rsi-rollout.js`
    with `args = r` (it fans the cells out with `parallel()` and returns when all are done).
* **`spawn_developer`** — spawn `Agent(subagent_type="dream-rsi:policy-developer", model=r.model,
  run_in_background=true, name="dream-dev-<version>", prompt=<contents of r.prompt_file> + "\n\nWrite the
  complete module to exactly: <output_file>")`, one per `r.output_files` entry, all in one message. Wait,
  then `dreamrsi step`.
* **`evaluating`** — finished attempts are being scored by a detached evaluator (slow evaluators such as
  LLM judges can take minutes per cell; `dreamrsi step` never blocks on them when called with `--async`,
  and a plain `dreamrsi step` while one is running just reports progress). Wait `retry_after_sec`
  (`sleep 30` in Bash, or a background `until` loop), then `dreamrsi step` again. Never re-spawn agents
  or run evaluations yourself while this is shown. Optional speed-up: after each agent returns you may
  run `dreamrsi evaluate <cell>` so scoring overlaps with the other agents.
* **`busy`** — another `dreamrsi step` is advancing the run (e.g. a hook or a second harness). Wait 5 s
  and call again.
* **`done`** — run `dreamrsi report`, summarize for the user (iterations, best score vs baseline,
  selected policy versions and their replay scores, cost split), then `dreamrsi loop stop`.
* Any other action (`finalize`, `dream`, `accept`, `select`) only appears with `--dry`; a normal
  `dreamrsi step` performs those itself. If `step` errors, read the message, fix the cause if it is
  environmental (evaluator missing, etc.), and re-run `dreamrsi step`; report persistent errors.

## Rules

- Spawn all agents of a batch in a single message; never serialize them.
- Never write into attempt directories or policy files yourself; the agents and the CLI own them.
- Never call `dreamrsi step --force` merely to speed things up; it turns unfinished attempts into
  recorded failures.
- Keep your own messages short: one line per round ("iter 2 round 3: 4 agents spawned"), and the report
  at the end. All state lives in `.dream-rsi/`; after compaction or restart, `dreamrsi status --brief`
  and `dreamrsi step` tell you exactly where you are.
- Model routing: discovery agents and the developer use the models in `task.json` (`agent.model`,
  `agent.developer_model`); the orchestrator (you) does not change them unless `--model` was passed.

Begin now: run step 0, then 1, then loop on 2.
