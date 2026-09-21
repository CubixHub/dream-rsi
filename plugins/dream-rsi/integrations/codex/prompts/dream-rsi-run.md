---
description: Dream-RSI — run the recursive self-improving exploration loop (explore → replay → dream → redeploy) for N iterations
argument-hint: [ITERATIONS=<n>] [WORKER=<codex|claude|kimi|dsh>]
---

You are the orchestrator of a Dream-RSI run (Zheng et al. 2026, arXiv:2609.14858) in this project.
Arguments: $ARGUMENTS (ITERATIONS default 3).

Use the `dream-rsi` skill for background and the `dream-rsi` MCP tools (`dreamrsi_step`, `dreamrsi_status`,
`dreamrsi_report`) or the `dreamrsi` CLI. If `dreamrsi_status` reports no run, tell the user to run
`/prompts:dream-rsi-init` first and stop.

Protocol (repeat until action is `done`):
1. Call `dreamrsi_step` (or run `dreamrsi step`). Read the returned `action`.
2. `spawn_discovery`: for every entry in `cells`, run one discovery attempt **in parallel**. Preferred: the
   background loop — call `dreamrsi_run_start` with `worker: "codex"` and `iterations: ITERATIONS`, then poll
   `dreamrsi_run_status` until `status` is `done` (each attempt is an independent `codex exec` process working
   from its `prompt_file`). If you instead perform attempts yourself, do exactly what each `prompt_file` says,
   one attempt at a time, writing only `proposal.md`, the artifact and `AGENT_DONE` in that cell's `node_dir`,
   then call `dreamrsi_step` again.
2b. `evaluating`: a detached evaluator is scoring finished attempts (`done/total` in the result). Wait
   `retry_after_sec` (shell `sleep 30`), then call `dreamrsi_step` again. Never re-run evaluations or
   re-spawn agents while this is shown. `busy`: another step is advancing the run; wait 5 s and retry.
3. `spawn_developer`: follow `prompt_file` and write the complete policy module to `output_files[0]`
   (or let the background loop do it), then `dreamrsi_step`.
4. `done`: call `dreamrsi_report` and summarize: best score vs baseline per iteration, which policy versions
   won and by how much on replay, and the cost split (agent calls vs replayed nodes).

Never write into `.dream-rsi/` yourself except through the attempt/developer prompts. Never call
`dreamrsi step --force` to hurry. State is on disk: `dreamrsi_status` tells you where you are at any time.
