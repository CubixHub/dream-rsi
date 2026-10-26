---
name: discover-report
description: Print the DiscoveryRSI report — hypotheses recorded, compiled investigation packages, current harness version.
allowed-tools: Bash(discoveryrsi *)
---

```!
discoveryrsi report 2>&1
```

Present the report. Offer to run `/dream-rsi:discover-credit` (credit ledger), `/dream-rsi:discover-replay`
(harness lineage), or export with `discoveryrsi export-sft`/`export-wiki` if the user wants them.
