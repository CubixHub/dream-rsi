---
name: discover-step
description: Perform exactly one DiscoveryRSI step (manual mode) — advance deterministic work and carry out the single returned action.
allowed-tools: Bash(discoveryrsi *), Read, Agent, SendMessage
---

# /dream-rsi:discover-step

Run `discoveryrsi step`, perform the returned action exactly as described in
`/dream-rsi:discover-run`'s operator protocol (spawn the listed cells in one message, wait for
them), then run `discoveryrsi status --brief` and stop. Do not loop.
