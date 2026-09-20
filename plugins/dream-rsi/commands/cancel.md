---
name: cancel
description: Disarm the Dream-RSI self-continuing loop (removes the loop marker; run state on disk is kept and can be resumed with /dream-rsi:run).
allowed-tools: Bash(dreamrsi *)
---

```!
dreamrsi cancel 2>&1
```

Confirm to the user that the loop is disarmed and that `/dream-rsi:run` resumes from the saved state.
