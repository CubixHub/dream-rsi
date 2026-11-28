---
name: dream-rsi
description: Use when the user mentions Dream-RSI, recursive self-improvement of exploration, replay simulators / "dreaming" over discovery history, exploration policies for a coding-agent search (algorithm engineering, kernel optimization, math optimization, config search), or wants a self-improving discovery loop in Claude Code. Explains the method (arXiv:2609.14858), the plugin's run directory, the operator protocol, the policy API, and how to define a task; and routes to /dream-rsi:init, /dream-rsi:run and the dreamrsi CLI. Not for one-shot coding, debugging, or searches without an automatic evaluator.
---

# Dream-RSI in Claude Code

**Paper.** Zheng et al., *Dream-RSI: Recursive Self-Improvement through Evolving Worlds*
(Google · DeepMind · UMD · UVA, Sep 2026, arXiv:2609.14858, https://www.dream-rsi.com). Full method
map: [references/method.md](references/method.md). Policy API: [references/policy-api.md](references/policy-api.md).
Operator protocol: [references/operator-protocol.md](references/operator-protocol.md).

## When it applies
All three must hold: (1) search over programs/configs scored by an **automatic evaluator**;
(2) each evaluation is **expensive** enough that exploration strategy matters; (3) discovery is run
**more than once**, so history accumulates. Otherwise answer the task directly.

## The loop (one outer iteration t)
1. **Online explore** — policy `π_t` (executable Python) picks batches of ≤ W cells of a
   branch×attempt grid; each cell = one discovery-agent attempt (`dream-rsi:discovery-agent` subagent,
   Appendix B.1 prompt) + one evaluator run → node with score `s_v`. Ends on empty batch or K1 rounds.
2. **Freeze** the tree as world `T_t`; history `H_t` = all worlds.
3. **Dream** — v0 = incumbent replayed over `H_t` (zero agent calls) and scored with Equation 1
   `V = max s_v − β1·N + β2·N/max(1,k)` (mean over worlds) plus a beta sweep; the
   `dream-rsi:policy-developer` subagent (Appendix B.2 prompt + feedback) writes v1; evaluate; … up to M.
4. **Select** argmax (incumbent included ⇒ never worse on replay; ties keep incumbent) → `π_{t+1}`.

## Where things live
`.dream-rsi/` in the project: `task.json` (W, K1, K2, M, β1, β2, grid caps, models, engine),
`problem.md`, `evaluate.*`, `baseline/`, `policies/policy.py` (incumbent),
`runs/iter_NNNN/{tree.json, attempts/bBBaAA/, live_cycle_manifest.json}` (one world each),
`dreams/iter_NNNN/{v0..vM, selection.json}`, `state.json`, `loop.local.json` (armed marker).

## How to drive it
- New task: `/dream-rsi:init` (or `--from-example toy-task`), fill `problem.md`, evaluator, baseline.
- Run: `/dream-rsi:run --iterations N`. The CLI `dreamrsi step` returns exactly one LLM action
  (`spawn_discovery` cells → spawn ALL as background subagents in one message; `spawn_developer`;
  `evaluating` → wait and step again, a detached evaluator is scoring; `busy` → wait 5 s; `done`).
  Evaluation is parallel (`eval_parallelism`, default W) and idempotent (`dreamrsi evaluate <cell>`). The plugin's Stop hook keeps the loop going until `done` or `/dream-rsi:cancel`.
- Offline/CI: `dreamrsi run --engine mock|headless --iterations N`; `dreamrsi selftest`.
- Inspect: `dreamrsi status --brief`, `dreamrsi report`, `dreamrsi replay --policy F --world runs/iter_0001`.

## Other harnesses (Codex CLI, Kimi Code CLI, kimi-cli, DSH)
Same loop, same files. Use the `dream-rsi` MCP tools (`dreamrsi_step`, `dreamrsi_status`, `dreamrsi_report`,
`dreamrsi_init`, `dreamrsi_run_start`/`dreamrsi_run_status`) or the `dreamrsi` CLI, and dispatch the
harness's own subagents for `spawn_discovery` / `spawn_developer` (Kimi: `dream-rsi-discovery`,
`dream-rsi-policy-developer`; DSH: `subagent`; Codex: `dreamrsi_run_start` with worker `codex`). Install with
`dreamrsi-install-harness <codex|kimi|kimi-cli|dsh>`. Details: [references/operator-protocol.md](references/operator-protocol.md).

## DiscoveryRSI: the research-hypothesis sibling loop
Same plugin, a second loop for growing a DAG of versioned research **hypotheses** instead of code
artifacts (arXiv:2610.23839, "Recursively Learning to Discover Valuable Hypotheses"; full design:
[../../docs/DISCOVERY-RSI.md](../../docs/DISCOVERY-RSI.md)). Use when the user wants to generate,
critique, and credit research hypotheses rather than optimize a scored artifact.
- `.discovery-rsi/` in the project: `task.json` (rounds/fanout/critique_pairs/max_cycles, per-role
  models -- default worker/model is Antigravity CLI `agy`), `question.md`,
  `records/{nodes,contributions,assessments,compiled}.jsonl` (linked research records),
  `harness/v*` (versioned role-prompt sets), `credit/ledger_cycle_*.json`.
- Drive it with `/dream-rsi:discover-init` then `/dream-rsi:discover-run --cycles N`, or the
  `discoveryrsi` CLI / its MCP tools (merged into this skill's own MCP server: `discoveryrsi_step`,
  `discoveryrsi_status`, `discoveryrsi_report`, `discoveryrsi_credit`, `discoveryrsi_export_sft`,
  `discoveryrsi_export_wiki`). `discoveryrsi step` returns one action (`spawn_roles`: one agent per
  cell, role in `{lead,generation,evolution,critique,progress,compiler,harness_editor}`, all
  spawned in one message, background; `done`; `busy`).
- Roles: Lead chooses directions/parents/operations; Generation/Evolution write hypotheses;
  **blinded** Critique compares pairs with author/harness/lineage stripped from its prompt;
  ancestor-aware Progress classifies a revision vs its predecessor; Compiler turns a selected
  hypothesis into an investigation-package task spec; Harness Editor (only during harness replay)
  proposes targeted role-prompt edits, accepted only via a matched development-evaluation that
  keeps the incumbent eligible.
- Credit optimization (`discoveryrsi credit`) is pure Python (zero agent calls): a TrueSkill-style
  pairwise rating update, bounded hypothesis weights, contributor shares, scientific-family
  credit caps. `discoveryrsi export-sft` writes credit-weighted JSONL for anyone who later wants
  to fine-tune a model on it -- this plugin does not train one itself.
- Other harnesses: the same CLI/MCP tools work identically; `agy`'s installer derives the seven
  role agents (`dream-rsi-discoveryrsi-<role>`) the same way it derives `dream-rsi-discovery`.

## Guardrails (from the paper and the spec)
- Policies are **prefix-only, deterministic code** with one `beta` knob and a `plan_grid`; they run in a
  sandbox behind an AST gate. Illegal/crashing versions are disqualified, never the run.
- Do not inject "semantic guidance" about where to search into the discovery prompt by default
  (paper §5.1: it underperforms history-as-simulator). `directions` in task.json is opt-in.
- Cost is counted in discovery-agent calls; replay is free. Report both.
