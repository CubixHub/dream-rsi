---
name: toggle
description: Toggle a Dream-RSI + Jev feature on the current run — screening (speculative pre-evaluation, default on), novelty, failure_triage, diagnosis, candidate_screen.
argument-hint: "<screening|novelty|failure_triage|diagnosis|candidate_screen> [on|off]"
allowed-tools: Bash(dreamrsi-jev *)
---

Run `dreamrsi-jev toggle $ARGUMENTS` and report the resulting state. Note for the user: toggling
`screening` changes what the online rollout records (screened attempts become score-less `screened` nodes),
so compare runs with it on and off rather than flipping it mid-iteration.
