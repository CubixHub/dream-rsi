---
name: step
description: Perform exactly one Dream-RSI step (manual mode) — advance deterministic work and carry out the single LLM action the CLI returns.
allowed-tools: Bash(dreamrsi *), Read, Agent, SendMessage
---

# /dream-rsi:step

Run `dreamrsi step`, perform the returned action exactly as described in `/dream-rsi:run`'s operator
protocol (spawn the listed agents in one message, wait for them), then run `dreamrsi status --brief` and
stop. Do not loop.
