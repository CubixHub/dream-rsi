---
name: discover-replay
description: Show harness (role-prompt-set) version lineage and the last acceptance verdict for matched development-evaluation (Section 3.4, Appendix A.4).
allowed-tools: Bash(discoveryrsi *), Read
---

```!
discoveryrsi replay 2>&1
```

Report the current harness version and its lineage. If `.discovery-rsi/harness/` has
`acceptance_v*.json` or `cycle_*/verdict.json` files, read the most recent one and summarize
whether the candidate role-prompt edit was accepted (and why — incumbent/candidate metric
comparison) or rejected (incumbent remains eligible either way).
