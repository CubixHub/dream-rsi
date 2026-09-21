# Changelog

## 1.1.0 — 2026-09-20
- Codex CLI, Kimi Code CLI, kimi-cli and DSH (web / tui / headless) integrations: `dreamrsi-install-harness`.
- `dreamrsi-mcp` stdio MCP server (9 tools) so every harness drives the loop natively.
- Headless worker engines: `dreamrsi run --engine headless --worker claude|codex|kimi|kimi-cli|dsh|custom`.
- Optional Honcho milestone logging (`memory.honcho`).
- 172 tests; MCP error-signalling fix.

## 1.0.0 — 2026-09-20
- Claude Code plugin: commands, agents, skill, hooks (self-continuing loop), Workflow script.
- Runtime: discovery trees, replay simulator, sandboxed policy execution, Equation 1 + beta sweep,
  online stepper, dreaming state machine, mock engine, toy task, 130 tests.
