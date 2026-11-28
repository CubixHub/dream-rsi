---
name: discover-cancel
description: Disarm the DiscoveryRSI self-continuing loop (removes the loop marker; run state on disk is kept and can be resumed with /dream-rsi:discover-run).
allowed-tools: Bash(discoveryrsi *)
---

```!
discoveryrsi cancel 2>&1
```

Confirm to the user that the loop is disarmed and `/dream-rsi:discover-run` resumes from saved state.
