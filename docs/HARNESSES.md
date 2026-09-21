# Multi-harness design: Claude Code, Codex CLI, Kimi Code CLI, kimi-cli, DSH (web / tui / headless)

Status: v1.1 (2026-09-20). Extends DESIGN.md; the core loop, data model and CLI are unchanged.

## Principle

The Dream-RSI loop is already harness-agnostic: all state is files under `.dream-rsi/` and all
deterministic work is `dreamrsi step`. A harness only has to provide three things:

| Need | Universal mechanism | Harness-native mechanism |
|---|---|---|
| **Call the loop** | `dreamrsi` CLI on PATH, or the **MCP server** `dreamrsi-mcp` (tools `dreamrsi_step`, `dreamrsi_status`, …) | Claude: plugin commands · Codex: `~/.codex/prompts/dream-rsi-*.md` (`/prompts:dream-rsi-run`) · Kimi Code: `/skill:dream-rsi` · DSH: skill + agent preset "Dream-RSI mode" |
| **Run W discovery agents in parallel** (+ the policy developer) | **worker engine**: `dreamrsi run --engine headless --worker {claude,codex,kimi,kimi-cli,dsh,custom}` spawns one non-interactive CLI process per attempt (thread pool, W at a time) | Claude: Agent tool subagents/teammates/Workflow · Kimi Code: custom agents (`~/.kimi-code/agents/dream-rsi-*.md`) dispatched as sub-agents · kimi-cli: `subagents:` in agent.yaml · DSH: `subagent` tool (background, continuable) |
| **Keep going until done** | `dreamrsi run` drives the whole loop itself (no hook needed) | Claude: Stop hook · Codex: Stop hook (`decision: block`, same schema) · Kimi Code: `[[hooks]] event="Stop"` (exit 2 + reason) · DSH: `ralph` tool / MCP `dreamrsi_run_start` |

Two operating modes per harness:

1. **Orchestrator mode** (interactive): the harness's main agent runs the operator protocol
   (`step` → spawn its own subagents → `step` …) using the harness's native subagent facility.
   Instructions come from the skill (`dream-rsi`) and, where supported, a slash command / prompt.
2. **Worker mode** (headless): `dreamrsi run --engine headless --worker <harness>` or the MCP tool
   `dreamrsi_run_start` runs the loop with that harness's CLI as the discovery/developer worker.
   This is the mode that works identically everywhere and is what the validation uses.

## Worker command table (`scripts/dream_rsi/workers.py`)

| worker | command (cwd = project dir) | verified |
|---|---|---|
| `claude` | `claude -p <prompt> --output-format json --model M --permission-mode acceptEdits --allowedTools Read,Write,Edit,Bash,Glob,Grep --plugin-dir <plugin> --no-chrome --strict-mcp-config --mcp-config '{"mcpServers":{}}'` | yes (headless demo) |
| `codex` | `codex exec --skip-git-repo-check -s workspace-write --ephemeral -C <project> -o <last.txt> [-m M] <prompt>` | yes (discovery + developer stages ran) |
| `kimi` (Kimi Code CLI) | `kimi -p <prompt> --output-format text --add-dir <node_dir> [-m M]` | yes (discovery + developer stages ran) |
| `kimi-cli` (Moonshot kimi-cli) | `kimi-cli --print --yolo --final-message-only -w <project> [-m M] -p <prompt>` | configured; API key expired on this box (401) |
| `dsh` | `dsh --profile headless <prompt>` | yes (full 1-iteration loop completed) |
| `custom` | `agent.command` template with `{prompt_file} {node_dir} {project_dir} {model}` | n/a |

The worker's cwd is the **project dir** (not the attempt dir) so per-directory memory hooks
(Honcho sessions) do not fork one session per attempt.

## MCP server (`scripts/dream_rsi/mcp_server.py`, `bin/dreamrsi-mcp`)

Stdio JSON-RPC (MCP 2025-03-26 subset: `initialize`, `ping`, `tools/list`, `tools/call`). Tools:
`dreamrsi_init`, `dreamrsi_step`, `dreamrsi_status`, `dreamrsi_report`, `dreamrsi_replay`,
`dreamrsi_loop`, `dreamrsi_run_start` (background loop with a worker), `dreamrsi_run_status`,
`dreamrsi_protocol` (returns the operator protocol), `dreamrsi_evaluate` (parallel/idempotent evaluation,
optionally detached). `dreamrsi_step` is asynchronous by default (`block: false`): it never waits on a
slow evaluator and instead returns `evaluating` with progress, so MCP client timeouts cannot strand a run. Every tool takes an optional `root`
(`.dream-rsi` path) or `project_dir`; default = discovery from the server's cwd or `DREAMRSI_ROOT`.

## Honcho (optional, off by default)

`task.json: memory.honcho = {enabled, base_url, workspace, peer, session}` or env `DREAMRSI_HONCHO=1`.
When enabled, the CLI posts one message per milestone (`iteration_frozen`, `policy_selected`,
`run_done`) to Honcho v3 (`POST /v3/workspaces/{ws}/sessions/{id}/messages`, creating the session and
peer on first use) so the run's progress is part of the user's memory. API key from
`HONCHO_API_KEY`, `~/.config/memory-stack/honcho.env`, or `~/.honcho/config.json`. Fail-open.

## Per-harness install (`bin/dreamrsi-install-harness <codex|kimi|kimi-cli|dsh|all> [--dry-run] [--uninstall]`)

| harness | files written (idempotent, backups `*.bak-dreamrsi-<ts>`) |
|---|---|
| Codex | `~/.codex/skills/dream-rsi` → symlink to plugin skill; `~/.codex/prompts/dream-rsi-{run,init,status,report,cancel}.md`; `[mcp_servers.dream-rsi]` in `~/.codex/config.toml`; `Stop` + `SessionStart` entries in `~/.codex/hooks.json` (Codex asks you to trust new hooks via `/hooks`) |
| Kimi Code CLI | `~/.agents/skills/dream-rsi` symlink; `~/.kimi-code/agents/dream-rsi-discovery.md`, `dream-rsi-policy-developer.md`, `dream-rsi-orchestrator.md`; `dream-rsi` entry in `~/.kimi-code/mcp.json`; `[[hooks]] event="Stop"` block in `~/.kimi-code/config.toml` |
| kimi-cli | `~/.kimi/agents/dream-rsi/agent.yaml` (+ `discovery.yaml`, `developer.yaml` subagents); `dream-rsi` in `~/.kimi/mcp.json` |
| DSH | `~/.dsh/skills/dream-rsi` symlink; `mcp-dream-rsi` row appended to `~/.dsh/profiles/{web,headless,dsh-tui}/cordis.patch.yml`; agent preset `~/.dsh/.agent-presets/dream-rsi/` (preset.yml, agent.cordis.yml derived from the installed standard preset with a Dream-RSI persona, skills/) |
| Claude Code | already a plugin (`claude plugin install dream-rsi@dream-rsi`) |

## Validation matrix (what "works natively" means here)

1. Each worker builder produces a runnable command (unit test) and a real 1-iteration loop
   completes with `--worker codex`, `--worker kimi`, `--worker dsh` on the toy task.
2. The MCP server answers `initialize`/`tools/list`/`tools/call dreamrsi_status` (unit test) and each
   harness can call `dreamrsi_status` through its own MCP client (headless smoke).
3. Installer dry-run reports every file; real install leaves configs valid (TOML/JSON parse) and the
   harness still boots headless.

## Codex approval gotcha

Codex auto-rejects MCP tool calls when `approval_policy = "never"` unless the server entry sets
`default_tools_approval_mode = "auto"` **and** the sandbox is full-access (`sandbox_mode = "danger-full-access"`,
this machine's default). Under `-s read-only` / `workspace-write` the call is still rejected
("MCP tool call requires approval, but approval policy is never"). The installer writes the key; the sandbox
is the user's choice. Workers (`codex exec` discovery attempts) do not need MCP at all.
