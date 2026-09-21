---
name: doctor
description: Check the Dream-RSI + Jev variant — API key presence, main plugin, and (if a key exists) one live System One call.
allowed-tools: Bash(dreamrsi-jev *)
---

Run `dreamrsi-jev doctor` and summarize. If the key is missing, tell the user to export `TYPESAFE_API_KEY`
(from https://console.typesafe.ai/) or put `TYPESAFE_API_KEY=...` in `~/.config/dream-rsi/typesafe.env`;
until then the variant runs in MOCK mode (deterministic placeholder judgments, for mechanics only).
