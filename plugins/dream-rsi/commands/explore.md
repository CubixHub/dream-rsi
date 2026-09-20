---
name: explore
description: Run exactly one Dream-RSI online exploration rollout (one iteration's discovery tree) with the current policy, then stop before dreaming.
argument-hint: "[--engine subagents|teammates]"
allowed-tools: Bash(dreamrsi *), Read, Agent, SendMessage
---

# /dream-rsi:explore — one online rollout

Follow the operator protocol of `/dream-rsi:run` (spawn ALL `spawn_discovery` cells in one message with
`subagent_type="dream-rsi:discovery-agent"`, background, wait, `dreamrsi step`), but **stop as soon as
`dreamrsi step --dry` reports the phase is `dream`** (i.e. the rollout was finalized). Do not arm the
loop marker. Finish by printing `dreamrsi status --brief` and the iteration's
`live_cycle_manifest.json` summary (probes, rounds, best vs baseline, agent calls).

Arguments: `$ARGUMENTS`
