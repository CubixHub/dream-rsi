# Dream-RSI for Claude Code

A native Claude Code plugin that runs the **Dream-RSI** loop — *Recursive Self-Improvement through
Evolving Worlds* (Zheng et al., Google · Google DeepMind · UMD · UVA, Sep 2026,
[arXiv:2609.14858](https://arxiv.org/abs/2609.14858), [dream-rsi.com](https://www.dream-rsi.com)) —
inside any Claude Code session, using Claude Code's own agents, hooks, agent teams and workflows.

> An agent must dream to recursively self-improve. History is the world it dreams in.

**What it does.** A coding agent explores a search space in parallel branches; every attempt becomes a
node of a *discovery tree* (workspace, artifact, evaluator verdict, score). The frozen tree is a
*replay simulator*: alternative exploration policies can be re-run against it at zero cost. A
policy-development agent rewrites the executable exploration policy from that replay feedback, the best
version by Equation 1 is redeployed for the next online round, and the pool of worlds grows. The coding
agent is never retrained — only the exploration policy improves.

## Install

```bash
# Claude Code (plugin)
claude plugin marketplace add ~/dream-rsi        # this repo is a local marketplace
claude plugin install dream-rsi@dream-rsi
# Codex CLI, Kimi Code CLI, kimi-cli, DSH (web / tui / headless)
~/dream-rsi/plugins/dream-rsi/bin/dreamrsi-install-harness all      # or: codex | kimi | kimi-cli | dsh
```

Requirements: Python 3.10+ (stdlib only). Claude Code ≥ 2.1.178 for the plugin; Codex CLI ≥ 0.154,
Kimi Code CLI ≥ 0.42, kimi-cli ≥ 1.39, DSH ≥ 0.1.5 for the other integrations.

## Harnesses

The loop is harness-agnostic: state is files in `.dream-rsi/`, deterministic work is `dreamrsi step`,
and the `dream-rsi` **MCP server** (`dreamrsi_step`, `dreamrsi_status`, `dreamrsi_report`,
`dreamrsi_run_start`, …) exposes it as native tools everywhere. See [docs/HARNESSES.md](docs/HARNESSES.md).

| Harness | Native surface | Parallel discovery agents | Keep-going |
|---|---|---|---|
| Claude Code | `/dream-rsi:*` commands, skill, agents, Stop hook | Agent tool subagents / teammates / Workflow | Stop hook |
| Codex CLI | `/prompts:dream-rsi-run` (+init/status/report/cancel), skill, MCP tools, hooks | `codex exec` workers via `dreamrsi_run_start` | Stop hook (`decision: block`) |
| Kimi Code CLI | `/skill:dream-rsi`, `kimi --agent dream-rsi-orchestrator`, MCP tools | `dream-rsi-discovery` / `dream-rsi-policy-developer` sub-agents or `kimi -p` workers | `[[hooks]] Stop` |
| kimi-cli | `kimi-cli --agent-file ~/.kimi/agents/dream-rsi/agent.yaml`, MCP tools | `dream-rsi-discovery` / `dream-rsi-developer` subagents or `kimi-cli --print` workers | loop driven by `dreamrsi run` |
| DSH web / tui / headless | "Dream-RSI mode" agent preset, `dream-rsi` skill, MCP tools in all three profiles | `subagent` tool or `dsh --profile headless` workers | `ralph` tool / `dreamrsi_run_start` |

Headless from any shell: `dreamrsi run --engine headless --worker codex|kimi|kimi-cli|dsh|claude --iterations N`.

## Honcho

Off by default. Set `task.json: memory.honcho.enabled = true` (or `DREAMRSI_HONCHO=1`) and the loop posts
one message per milestone (`iteration_frozen`, `dream_started`, `policy_selected`, `run_done`) to the local
Honcho (workspace `infra`, session `dream-rsi-<task>`, peer = `memory.honcho.peer`). Fail-open.

## Quick start

```
/dream-rsi:init --from-example toy-task      # scaffold .dream-rsi/ with a demo task
/dream-rsi:run --iterations 2                # online explore → freeze → dream → select, ×2
/dream-rsi:report
```

Offline (no session): `dreamrsi selftest` · `dreamrsi run --engine mock --iterations 2` ·
`dreamrsi run --engine headless --iterations 1` (uses `claude -p` workers).

## Your own task

`/dream-rsi:init`, then fill in `.dream-rsi/`:

| file | role (paper §3) |
|---|---|
| `problem.md` | statement the *discovery agent* reads: artifact to write, constraints, scoring |
| `evaluate.py` (any command) | the fixed *evaluator*: writes `{node_dir}/eval/score.json` = `{"score", "valid", "fail_class", "error", "metrics"}` |
| `baseline/<eval_program>` | the workspace every branch is opened from |
| `policies/policy.py` | the *exploration policy* (starts as the paper's parallel-refine baseline) |
| `task.json` | W, K1, K2, M, β1, β2, grid caps, models, engine, score direction/scale |

## How it maps to Claude Code

| Dream-RSI | Claude Code |
|---|---|
| orchestration layer | `dreamrsi step` CLI (deterministic state machine) driven by the main session |
| discovery agent | `dream-rsi:discovery-agent` subagents, W per round in one message (or teammates / Workflow / `claude -p`) |
| replay simulator + Eq. 1 | pure Python, sandboxed policy execution, prefix-observable by construction |
| policy-development agent | `dream-rsi:policy-developer` subagent with the paper's Appendix B.2 prompt + replay feedback |
| "keep going" | `Stop` hook re-injects the next action while the loop is armed; `SessionStart`/`PreCompact` re-inject state |

Docs: [docs/DESIGN.md](docs/DESIGN.md) · [docs/SPEC.md](docs/SPEC.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
[docs/TASKS.md](docs/TASKS.md). The paper is in `docs/Dream-RSI.pdf`.

## Tests

```bash
cd plugins/dream-rsi && bash tests/run_tests.sh
plugins/dream-rsi/bin/dreamrsi selftest
```

## Credits

Method and prompts: Zheng et al. (2026). Independent implementation; the authors' code is unreleased at
the time of writing. Related independent implementations consulted: `Harkit2004/dream-rsi-skill`,
`xxxxkkkqq/dream-loop`.
