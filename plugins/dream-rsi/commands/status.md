---
name: status
description: Show the Dream-RSI run state — iteration, phase, pending batch, dream versions, loop marker.
allowed-tools: Bash(dreamrsi *)
---

```!
dreamrsi status 2>&1
```

```!
dreamrsi loop status 2>&1
```

Summarize the above for the user in 3–5 lines (iteration/phase, what is pending, whether the loop
marker is armed and for which session). If the user asked a specific question, answer it from this output.
