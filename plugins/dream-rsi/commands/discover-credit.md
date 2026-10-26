---
name: discover-credit
description: Print the current hypothesis credit ledger (TrueSkill-style ratings, hypothesis weights, contributor shares, trajectory weights) — pure Python, zero agent calls.
allowed-tools: Bash(discoveryrsi *)
---

```!
discoveryrsi credit 2>&1
```

Summarize: which hypotheses have the highest weight (`hypothesis_weights`), which histories
(agent trajectories) earned the most credit (`trajectory_weights`/`balanced`), and note any
duplicates suppressed. Remind the user this is Appendix B's credit model used to weight
supervision for later fine-tuning (`discoveryrsi export-sft`) — this plugin does not train a
model itself.
