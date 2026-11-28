# Multi-harness design: Claude Code, Codex CLI, Kimi Code CLI, kimi-cli, DSH (web / tui / headless), Antigravity CLI

Status: v1.6 (2026-10-26; mixed worker pool + agy re-verified at 1.4.7). Extends DESIGN.md; the core loop, data model and CLI are unchanged.

## Mixed worker pool (1.5.0, `scripts/dream_rsi/workers.py`)

`agent.worker` (task.json) / `--worker` may name more than one harness: a comma-separated string
(`"claude,agy"`), a list, or a weighted map/string (`{"claude": 2, "agy": 1}` or `"claude:2,agy:1"`).
`workers.parse_worker_pool` validates each name, drops any not on PATH (one warning; raises if none
are left), and `workers.expand_pool` turns weights into a round-robin cycle. Only the **headless**
engine can act on this — the in-session engines (subagents/teammates/workflow) are always "claude"
(the session itself), since they cannot invoke a different harness's own CLI as a subagent.
`rollout.materialize_batch` assigns each discovery cell a harness deterministically by its position
in the batch (the single source of truth: the same assignment is recorded on the cell, read back by
`HeadlessEngine`, and recorded as `Node.harness`/`Node.harness_model` in `tree.json`). The developer
stage is single-harness: `agent.developer_worker`, else the pool's first entry.

Per-harness, per-role models: `agent.worker_models = {"<harness>": {"discovery": "<model>",
"developer": "<model>"}}` (e.g. agy models from `agy models`: `gemini-4-argon-{low,medium,high}`,
`gemini-3.8-flash-{low,medium,high}`, `claude-*-5-5-*`, `gpt-oss-120b-medium`), resolved by
`workers.resolve_model` — the same function `rollout.py` uses to stamp provenance and `engines.py`
uses for the actual `--model` flag, so what gets recorded always matches what was run.

`DREAMRSI_DEFAULT_WORKER` env (or task.json `agent.default_worker`) sets the worker when none is
explicitly configured — `dream-rsi:init`/`dreamrsi init` writes it into a *new* task's `agent.worker`
when the env var is set and no `--worker` was passed; the plugin's own built-in default stays
`"claude"` for everyone else.

## Contribution record (DiscoveryRSI, arXiv:2610.23839 — 1.5.0)

Every recorded node carries `harness` and `harness_model` (default `"claude"`/`null`, so older
`tree.json` files still load). `dreamrsi report` adds a "Per-harness summary" table (attempts, valid
rate, best score, mean score) once more than one harness has actually run, or the single harness
isn't `"claude"` — so it's easy to see which harness explores best on a given task. The memory layer
carries this through too: Honcho peers are harness-named (`<harness>-dream-discovery` /
`<harness>-dream-developer`, e.g. `agy-dream-discovery`), lessons are recorded under the node's own
harness peer, recall queries both that peer and the shared, harness-agnostic pool peer
(`dream-rsi-pool`), and the LLM Wiki / Cognee outputs include a harness column.

## Principle

The Dream-RSI loop is already harness-agnostic: all state is files under `.dream-rsi/` and all
deterministic work is `dreamrsi step`. A harness only has to provide three things:

| Need | Universal mechanism | Harness-native mechanism |
|---|---|---|
| **Call the loop** | `dreamrsi` CLI on PATH, or the **MCP server** `dreamrsi-mcp` (tools `dreamrsi_step`, `dreamrsi_status`, …) | Claude: plugin commands · Codex: `~/.codex/prompts/dream-rsi-*.md` (`/prompts:dream-rsi-run`) · Kimi Code: `/skill:dream-rsi` · DSH: skill + agent preset "Dream-RSI mode" · Antigravity: `dream-rsi` skill + `dream-rsi` entry in `~/.gemini/config/mcp_config.json` |
| **Run W discovery agents in parallel** (+ the policy developer) | **worker engine**: `dreamrsi run --engine headless --worker {claude,codex,kimi,kimi-cli,dsh,agy,custom}` spawns one non-interactive CLI process per attempt (thread pool, W at a time) | Claude: Agent tool subagents/teammates/Workflow · Kimi Code: custom agents (`~/.kimi-code/agents/dream-rsi-*.md`) dispatched as sub-agents · kimi-cli: `subagents:` in agent.yaml · DSH: `subagent` tool (background, continuable) · Antigravity: `invoke_subagent` with the plugin's `dream-rsi-discovery` / `dream-rsi-policy-developer` agents |
| **Keep going until done** | `dreamrsi run` drives the whole loop itself (no hook needed) | Claude: Stop hook · Codex: Stop hook (`decision: block`, same schema) · Kimi Code: `[[hooks]] event="Stop"` (exit 2 + reason) · DSH: `ralph` tool / MCP `dreamrsi_run_start` · Antigravity: plugin `hooks.json` `Stop` hook (`{"decision":"continue"}` + reason) |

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
| `agy` (Antigravity CLI) | `agy -p <prompt> --output-format json --dangerously-skip-permissions --print-timeout 0 --add-dir <node_dir> [--model M]` | yes (full 1-iteration loop completed, 2026-09-21; re-verified against agy 1.4.7 2026-10-26, incl. in a `claude,agy` mixed pool — command shape unchanged, `--effort` available via `agent.worker_args`) |
| `custom` | `agent.command` template with `{prompt_file} {node_dir} {project_dir} {model}` | n/a |

The worker's cwd is the **project dir** (not the attempt dir) so per-directory memory hooks
(Honcho sessions) do not fork one session per attempt.

**Child env isolation from the Honcho Claude Code plugin (1.5.0).** Every worker subprocess
inherits this process's environment, including — for a `claude` worker — the separately-installed
Honcho Claude Code **plugin**'s own ambient hooks and `HONCHO_WORKSPACE`/`HONCHO_WORKSPACE_ID`. Left
alone, that plugin records the worker's raw discovery/developer prompt as a message from the user's
own Honcho peer on every run (found from a leftover session in a real workspace); Dream-RSI's own
memory layer (`memory.py`/`memory_record.py`, above) already records structured attempts and
lessons, so that capture is redundant and polluting. `workers.run_worker` therefore sets
`HONCHO_ENABLED=false` in the child env by default for every harness (a no-op where the plugin
isn't installed). Opt back in with task.json `agent.worker_honcho_hooks: true`, or set
`agent.worker_env` (a dict merged into the child env last, so it always wins over both the default
and the opt-out) for finer control.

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

## Per-harness install (`bin/dreamrsi-install-harness <codex|kimi|kimi-cli|dsh|agy|all> [--dry-run] [--uninstall]`)

| harness | files written (idempotent, backups `*.bak-dreamrsi-<ts>`) |
|---|---|
| Codex | `~/.codex/skills/dream-rsi` → symlink to plugin skill; `~/.codex/prompts/dream-rsi-{run,init,status,report,cancel}.md`; `[mcp_servers.dream-rsi]` in `~/.codex/config.toml`; `Stop` + `SessionStart` entries in `~/.codex/hooks.json` (Codex asks you to trust new hooks via `/hooks`) |
| Kimi Code CLI | `~/.agents/skills/dream-rsi` symlink; `~/.kimi-code/agents/dream-rsi-discovery.md`, `dream-rsi-policy-developer.md`, `dream-rsi-orchestrator.md`; `dream-rsi` entry in `~/.kimi-code/mcp.json`; `[[hooks]] event="Stop"` block in `~/.kimi-code/config.toml` |
| kimi-cli | `~/.kimi/agents/dream-rsi/agent.yaml` (+ `discovery.yaml`, `developer.yaml` subagents); `dream-rsi` in `~/.kimi/mcp.json` |
| DSH | `~/.dsh/skills/dream-rsi` symlink; `mcp-dream-rsi` row appended to `~/.dsh/profiles/{web,headless,dsh-tui}/cordis.patch.yml`; agent preset `~/.dsh/.agent-presets/dream-rsi/` (preset.yml, agent.cordis.yml derived from the installed standard preset with a Dream-RSI persona, skills/) |
| Antigravity CLI (`agy`) | plugin directory `~/.gemini/config/plugins/dream-rsi/` (`plugin.json`; `skills/dream-rsi` + `skills/dream-rsi-jev` symlinks; agents `dream-rsi-orchestrator.md` (main agent), `dream-rsi-discovery.md` and `dream-rsi-policy-developer.md` (subagents built from the plugin's own agent files); `hooks.json` with the `Stop` hook `integrations/agy/hooks/stop-hook-agy.sh`); `dream-rsi` server in `~/.gemini/config/mcp_config.json`. `agy plugin install plugins/dream-rsi` also works (the repo ships a root `plugin.json` for it) but copies the plugin and does not register the MCP server or the Stop hook. |
| Claude Code | already a plugin (`claude plugin install dream-rsi@dream-rsi`) |

## Validation matrix (what "works natively" means here)

1. Each worker builder produces a runnable command (unit test) and a real 1-iteration loop
   completes with `--worker codex`, `--worker kimi`, `--worker dsh` on the toy task.
2. The MCP server answers `initialize`/`tools/list`/`tools/call dreamrsi_status` (unit test) and each
   harness can call `dreamrsi_status` through its own MCP client (headless smoke).
3. Installer dry-run reports every file; real install leaves configs valid (TOML/JSON parse) and the
   harness still boots headless.

## Antigravity CLI notes

- Customization model (from agy's bundled `agy-customizations` skill): plugins live under a customization root
  (`~/.gemini/config/plugins/<name>/`), agents are Markdown with frontmatter (`mainAgent: true` makes the agent
  selectable with `agy --agent <name>` and listed by `agy agents`; `subagent: true` marks it for `invoke_subagent`),
  skills are `skills/<name>/SKILL.md`, hooks are a named map in `hooks.json` (`Stop` handlers receive camelCase JSON
  on stdin — `workspacePaths`, `conversationId`, `terminationReason` — and answer `{"decision": "continue", "reason": …}`).
- Verified 2026-09-21 with agy 1.2.7: `agy agents` lists `dream-rsi-orchestrator`; a headless orchestrator turn saw both
  subagents and both skills and called `dreamrsi_status` through the MCP server; `agy plugin validate` reports
  2 skills, 3 agents, 1 hook; the `agy` worker completed a full 1-iteration loop on the toy task.
- The Stop hook is global to the plugin, so it also fires inside headless worker attempts; the hook exits immediately when
  `DREAMRSI_WORKER` is set (the worker engine sets it), only re-enters on `terminationReason = model_stop`, and only
  when the workspace holds an armed `.dream-rsi/loop.local.json` (`dreamrsi loop start`).
- `--dangerously-skip-permissions` is required for unattended worker attempts; the project directory must be a trusted
  workspace (`~/.gemini/antigravity-cli/settings.json: trustedWorkspaces`).

## Codex approval gotcha

Codex auto-rejects MCP tool calls when `approval_policy = "never"` unless the server entry sets
`default_tools_approval_mode = "auto"` **and** the sandbox is full-access (`sandbox_mode = "danger-full-access"`,
this machine's default). Under `-s read-only` / `workspace-write` the call is still rejected
("MCP tool call requires approval, but approval policy is never"). The installer writes the key; the sandbox
is the user's choice. Workers (`codex exec` discovery attempts) do not need MCP at all.
