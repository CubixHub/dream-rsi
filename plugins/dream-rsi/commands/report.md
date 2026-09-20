---
name: report
description: Print the Dream-RSI report — per-iteration results, cost split (online agent calls vs replay), selections, best artifact.
allowed-tools: Bash(dreamrsi *)
---

```!
dreamrsi report 2>&1
```

Present the report to the user. Highlight: best score vs baseline per iteration, which policy versions
were selected and by how much they beat the incumbent on replay, and the ratio of replayed nodes to
online agent calls (the paper's headline efficiency claim).
