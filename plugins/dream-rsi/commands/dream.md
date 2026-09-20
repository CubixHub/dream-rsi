---
name: dream
description: Run the Dream-RSI offline phase only — replay the incumbent policy over all recorded worlds, spawn the policy-developer for M-1 revisions, select the best version and deploy it.
allowed-tools: Bash(dreamrsi *), Read, Agent
---

# /dream-rsi:dream — dreaming-based policy improvement

Preconditions: at least one frozen world (`dreamrsi status` lists `worlds`). If the current phase is
`explore` with an unfinished rollout, tell the user to finish it with `/dream-rsi:explore` first.

Protocol: `dreamrsi step` → on `spawn_developer`, spawn one
`Agent(subagent_type="dream-rsi:policy-developer", model=r.model, run_in_background=true)` per
`output_files` entry (prompt = contents of `r.prompt_file` + the exact output path), wait, `dreamrsi step`
again; repeat until `step --dry` shows phase `explore` (selection done) or `done`. Then print the
`selection.json` summary: winner, mean replay score of every version, and the note (incumbent retained or
beaten by how much). Do not arm the loop marker.
