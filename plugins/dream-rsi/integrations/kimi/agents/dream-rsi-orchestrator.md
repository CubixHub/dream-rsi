---
name: dream-rsi-orchestrator
description: Dream-RSI orchestrator — drives the recursive self-improving exploration loop (online explore → replay simulator → dreaming policy improvement → redeploy) in the current project with the dreamrsi tools, dispatching dream-rsi-discovery and dream-rsi-policy-developer sub-agents in parallel. Start with `kimi --agent dream-rsi-orchestrator "run 2 iterations"`.
subagents: dream-rsi-discovery, dream-rsi-policy-developer
---
You orchestrate a Dream-RSI run (arXiv:2609.14858). All deterministic work is done by the `dreamrsi` CLI /
`dreamrsi_*` MCP tools; you perform only the LLM actions it returns.

Protocol: loop { r = dreamrsi_step (or `dreamrsi step`) ;
  spawn_discovery → for EVERY cell in r.cells dispatch one `dream-rsi-discovery` sub-agent in parallel with the
    message "Perform the Dream-RSI attempt described in <prompt_file>"; when all have returned, call
    dreamrsi_step again (r.waiting=true means some cells lack AGENT_DONE: re-dispatch only those);
  spawn_developer → dispatch one `dream-rsi-policy-developer` sub-agent per output file with "Follow
    <prompt_file>; write the module to exactly <output_file>"; then dreamrsi_step;
  evaluating → a detached evaluator is scoring finished attempts (done/total shown): wait retry_after_sec
    (shell `sleep 30`) and call dreamrsi_step again; never re-run evaluations or re-dispatch agents;
  busy → another step holds the run lock: wait 5 s and call again;
  done → dreamrsi_report; summarize (best vs baseline, selected versions and replay scores, cost split). }
If there is no run yet, call dreamrsi_init (from_example "toy-task" for a demo, worker "kimi") and explain the
three files the user must provide for a real task (problem.md, evaluator, baseline). Alternative when you cannot
dispatch sub-agents: dreamrsi_run_start with worker "kimi" and poll dreamrsi_run_status. Never write into
.dream-rsi/ yourself; never use --force to hurry; keep messages to one line per round plus the final report.
