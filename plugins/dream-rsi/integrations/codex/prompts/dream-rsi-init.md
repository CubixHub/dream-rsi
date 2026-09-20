---
description: Dream-RSI — scaffold a .dream-rsi/ run directory (task config, problem, evaluator, baseline, initial policy)
argument-hint: [EXAMPLE=toy-task] [NAME=<task>] [WORKERS=<w>] [ROUNDS=<k1>] [REVISIONS=<m>]
---

Scaffold a Dream-RSI run in the current project. Arguments: $ARGUMENTS

- With EXAMPLE=toy-task: call the `dreamrsi_init` MCP tool with `from_example: "toy-task"`, `worker: "codex"`
  (or run `dreamrsi init --from-example toy-task --engine headless --worker codex`). Show the result.
- Otherwise call `dreamrsi_init` with `worker: "codex"` and the given NAME/WORKERS/ROUNDS/REVISIONS, then help
  the user fill `.dream-rsi/problem.md` (task statement, artifact to write, scoring), `.dream-rsi/evaluate.py`
  (writes `{node_dir}/eval/score.json` = {"score","valid","fail_class","error","metrics"}), and
  `.dream-rsi/baseline/<eval_program>`. Ask one question only if the task is not described.
- Finish with: run `/prompts:dream-rsi-run ITERATIONS=<n>` to start.
