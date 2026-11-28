---
name: discover-run
description: Run the DiscoveryRSI loop (Lead → Generation/Evolution → blinded Critique → Progress → Compile → Credit → Harness Replay → Rediscover) in this session for N cycles. Self-continuing via the plugin's Stop hook.
argument-hint: "[--cycles N]"
allowed-tools: Bash(discoveryrsi *), Bash(${CLAUDE_PLUGIN_ROOT}/bin/discoveryrsi *), Read, Agent, SendMessage
---

# /dream-rsi:discover-run — orchestrate the DiscoveryRSI loop

You are the **orchestration layer** of a DiscoveryRSI run. The deterministic half (linked
records, credit optimization, harness-replay bookkeeping, state) is the `discoveryrsi` CLI. Your
half is the LLM work it asks for: spawning one role agent per listed cell, in parallel, and
waiting for them.

Arguments given: `$ARGUMENTS`

## 0. Preconditions

```!
discoveryrsi status --brief 2>&1 || echo "NO_RUN: run /dream-rsi:discover-init first"
```

## 1. Arm the loop marker

Run: `discoveryrsi loop start --cycles N --session-id <your session id if known, else omit>`.

## 2. The operator protocol (repeat until `done`)

```
r = discoveryrsi step    # JSON: {"action": ..., ...}
```

* **`spawn_roles`** — `r.cells` lists role invocations (`id`, `role`, `prompt_file`, `output_file`,
  `model`, `agent_type`). For EVERY cell, in ONE message, spawn
  `Agent(subagent_type=c.agent_type, model=c.model, run_in_background=true, name=c.id,
  prompt=<full contents of c.prompt_file>)`. Read each `prompt_file` first (small). The agent must
  write its structured JSON output to EXACTLY `c.output_file` and nothing else, then stop. Wait
  for every spawned agent, then run `discoveryrsi step` again. If some cells are still missing
  output after waiting, re-spawn only those (or `discoveryrsi step --force` to record them as
  invalid and move on).
* **`harness_accept` / credit / compile actions** — these run entirely inside the CLI (pure
  Python, or small headless worker sub-runs for matched development-evaluation); just run
  `discoveryrsi step` again, it may take a little longer than usual for `harness_accept`.
* **`busy`** — wait 5s and call again.
* **`done`** — run `discoveryrsi report`, summarize (hypotheses recorded, compiled investigation
  packages, credit ledger highlights, current harness version), then `discoveryrsi loop stop`.
  Offer `/dream-rsi:discover-credit`, `/dream-rsi:discover-replay`, and exporting with
  `export-sft`/`export-wiki` if the user wants them.

## Rules

- Spawn all cells of a batch in a single message; never serialize them.
- Never fabricate a role's structured output yourself — only the spawned agent writes it.
- Critique prompts are already blinded by the CLI (no author/harness/model/lineage); do not add
  any of that back in when relaying the prompt.
- Keep your own messages short; all state lives in `.discovery-rsi/`.

Begin now: run step 0, then 1, then loop on 2.
