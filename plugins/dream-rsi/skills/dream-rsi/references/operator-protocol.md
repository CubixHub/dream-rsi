# Operator protocol (the orchestrating Claude session)

```
loop:
  r = `dreamrsi step --async`                  # JSON action; --async = never block on evaluation
                                               # (MCP tool dreamrsi_step is async unless block=true)
  spawn_discovery → for each r.cells[i]: Read r.cells[i].prompt_file;
                    Agent(subagent_type="dream-rsi:discovery-agent", model=r.model,
                          run_in_background=true, name="dream-w<b>-a<a>", prompt=<prompt text>)
                    — ALL in one message; wait for all completions; continue loop
                    (r.waiting=true ⇒ re-spawn only listed cells; `--force` evaluates as-is)
  spawn_developer → for each r.output_files[j]:
                    Agent(subagent_type="dream-rsi:policy-developer", model=r.model,
                          run_in_background=true, prompt=<r.prompt_file text> + "Write to <output_file>")
                    — wait; continue loop
  evaluating      → a detached evaluator is scoring finished attempts (done/total shown): wait
                    retry_after_sec, then step again; never re-run evaluations or re-spawn agents
  busy            → another step holds the run lock: wait 5 s, step again
  done            → `dreamrsi report`; summarize; `dreamrsi loop stop`
```

Engines: `subagents` (default), `teammates` (agent teams on: one persistent `dream-worker-<branch>`
per branch, re-messaged per round with SendMessage), `workflow` (Workflow tool running
`workflows/dream-rsi-rollout.js` with `args = r`), `headless` / `mock` (`dreamrsi run`, no session).

Self-continuation: `/dream-rsi:run` arms `.dream-rsi/loop.local.json`; the Stop hook blocks stopping and
re-injects the next action until `done`. `/dream-rsi:cancel` disarms. State is always on disk:
`dreamrsi status --brief` after compaction/restart.

## Per-harness dispatch

| harness | discovery / developer | notes |
|---|---|---|
| Claude Code | `Agent(subagent_type="dream-rsi:discovery-agent" / "dream-rsi:policy-developer", run_in_background=true)` | Stop hook continues the loop |
| Codex CLI | `dreamrsi_run_start(worker="codex")` + `dreamrsi_run_status`, or perform prompts yourself | `/prompts:dream-rsi-run`; Stop hook needs trust via `/hooks` |
| Kimi Code CLI | sub-agents `dream-rsi-discovery`, `dream-rsi-policy-developer` (parallel) | `kimi --agent dream-rsi-orchestrator`; `[[hooks]] Stop` continues |
| kimi-cli | subagents `dream-rsi-discovery`, `dream-rsi-developer` | `kimi-cli --agent-file ~/.kimi/agents/dream-rsi/agent.yaml` |
| DSH | `subagent` (background, one per cell), `ralph` for long runs | "Dream-RSI mode" preset; MCP tools in web/tui/headless |
