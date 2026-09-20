---
name: help
description: Explain the Dream-RSI plugin — what the loop does, the commands, the run directory, and how to define a task.
---

# Dream-RSI plugin

Implements **Dream-RSI: Recursive Self-Improvement through Evolving Worlds** (Zheng et al., Google /
DeepMind / UMD / UVA, arXiv:2609.14858, https://www.dream-rsi.com) as a native Claude Code loop.

**The idea.** A coding agent explores a search space in parallel branches; every attempt is recorded as
a node (workspace, artifact, evaluator verdict, score) in a *discovery tree*. The frozen tree is a
*replay simulator*: any alternative exploration policy can be re-run against it for free. A
policy-development agent rewrites the policy code from that replay feedback (M versions), the best one by
Equation 1 is redeployed for the next online round, and the pool of worlds grows. The coding agent never
changes; only the exploration policy does.

**Commands**
- `/dream-rsi:init [--from-example toy-task]` — scaffold `.dream-rsi/` (task.json, problem.md, evaluator, baseline, baseline policy)
- `/dream-rsi:run --iterations N` — full loop, self-continuing (Stop hook), parallel discovery agents
- `/dream-rsi:explore` — one online rollout · `/dream-rsi:dream` — one offline phase · `/dream-rsi:step` — one step
- `/dream-rsi:status` · `/dream-rsi:report` · `/dream-rsi:cancel`

**CLI** (also usable from Bash, added to PATH by the plugin): `dreamrsi init|step|status|report|replay|run|selftest|loop|cancel`.
`dreamrsi run --engine mock --iterations 2` runs the whole loop offline; `dreamrsi run --engine headless`
uses `claude -p` workers without an interactive session.

**Run directory** `.dream-rsi/`: `task.json`, `problem.md`, `evaluate.*`, `baseline/`, `policies/policy.py`
(incumbent), `runs/iter_NNNN/` (tree.json + attempts/ = one world), `dreams/iter_NNNN/` (v0..vM, feedback,
selection.json), `state.json`.

**Knobs** (task.json): `workers` W · `rounds_k1` · `replay_rounds_k2` · `revisions_m` M ·
`beta1`/`beta2` (Eq. 1) · `beta_sweep`/`pareto_lambda` (B.2 feedback) · `grid.hard_max_*` ·
`agent.engine` (subagents|teammates|headless|mock|workflow) · `agent.model`/`developer_model` ·
`score_direction`/`score_scale` · `candidates_per_revision` (extension: parallel developer candidates).

Explain whichever part the user asked about; if nothing specific, give this overview and suggest
`/dream-rsi:init --from-example toy-task` then `/dream-rsi:run --iterations 2` as a first try.
