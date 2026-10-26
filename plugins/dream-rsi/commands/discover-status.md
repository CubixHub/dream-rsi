---
name: discover-status
description: Show the DiscoveryRSI run state — cycle, phase, substep, node/compiled counts, loop marker.
allowed-tools: Bash(discoveryrsi *)
---

```!
discoveryrsi status 2>&1
```

```!
discoveryrsi loop status 2>&1
```

Summarize in 3-5 lines (cycle/phase/substep, what is pending, whether the loop marker is armed).
If the user asked a specific question, answer it from this output.
