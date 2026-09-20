---
name: init
description: Scaffold a Dream-RSI run directory (.dream-rsi/) in the current project — task config, problem statement, evaluator, baseline, initial exploration policy.
argument-hint: "[--from-example toy-task] [--name N] [--eval-program FILE] [--evaluate CMD] [--workers W] [--rounds K1] [--revisions M] [--engine subagents|teammates]"
allowed-tools: Bash(dreamrsi *), Read, Write, Edit, Glob, AskUserQuestion
---

# /dream-rsi:init

Arguments: `$ARGUMENTS`

1. If `--from-example toy-task` is present (or the user wants a demo), run
   `dreamrsi init --from-example toy-task $ARGUMENTS` and show the printed summary. Done.
2. Otherwise run `dreamrsi init $ARGUMENTS`. This writes `.dream-rsi/task.json`, a `problem.md`
   template, an `evaluate.py` template, an empty `baseline/`, and the baseline exploration policy.
3. Then help the user make the run real. Dream-RSI needs three things (paper §3: fixed discovery agent,
   fixed evaluator, programmable exploration policy):
   - **`problem.md`** — the task statement the discovery agent reads: what artifact to write
     (`eval_program`), constraints, how it is scored, and any local smoke-test command.
   - **`evaluate.py`** (or any command in `task.json:evaluate`) — deterministic scorer. Contract: given
     `{node_dir}`, write `{node_dir}/eval/score.json` with
     `{"score": number|null, "valid": bool, "fail_class": "ok|compile|runtime|timeout|invalid|env", "error": str|null, "metrics": {}}`.
     Set `score_direction` to `min` for lower-is-better metrics and `score_scale` so canonical scores are
     roughly O(1) (Equation 1's β1/β2 defaults assume that).
   - **`baseline/<eval_program>`** — the starting artifact every branch is opened from (plus an optional
     `baseline/proposal.md`). `dreamrsi init` evaluates it once to establish `baseline_score`.
   If the user has not described their task, ask (one question) what is being optimized and how it is
   measured, then write these files with them. Only ask what you cannot infer from the project.
4. Explain the knobs briefly: `workers` (W, parallel attempts per round), `rounds_k1` (online decision
   rounds), `replay_rounds_k2`, `revisions_m` (policy versions per dreaming round, incl. incumbent),
   `grid.hard_max_*`, `agent.model` / `agent.developer_model`, `agent.engine`.
5. Finish with: "Run `/dream-rsi:run --iterations N` to start." Do not start the loop from here.
