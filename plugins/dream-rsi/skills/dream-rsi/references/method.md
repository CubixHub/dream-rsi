# Paper → plugin map (Dream-RSI, arXiv:2609.14858)

| Paper | Plugin |
|---|---|
| §3 discovery tree: root `r`, primary parent, node = workspace + artifact + diagnostics + `s_v` | `tree.py` — branch×attempt grid cells `bBBaAA`; attempt 0 opens a branch from `baseline/`, attempt k+1 refines k (workspace copied from parent) |
| §3 eligible set `A(T) = {r} ∪ leaves`, batch `C ⊆ A(T)`, `|C| ≤ W` | `question.legal_actions()` = unopened roots ∪ one frontier per opened branch; `probe_batch` enforces ≤ W, no duplicates, legality |
| §3 online rollout: K1 rounds, stochastic transition (agent generates) | `rollout.py` online stepper + `dream-rsi:discovery-agent` subagents + `evaluate.py`; `rollout_state.json` records batches |
| §3 offline replay: reveal earliest unrevealed child of root / unique child of a leaf / ∅ | `question._probe_replay` (root cell reveals attempt 0 if recorded; frontier reveals next recorded attempt; else nothing and branch exhausted) |
| §3 termination: empty batch, K2, or all revealed | `_policy_child.py` stop_reason ∈ {empty_batch, max_rounds, all_revealed} |
| Eq. 1 replay objective; `V^m` = mean over worlds; argmax with incumbent included | `scoring.replay_score`, `dream.evaluate_version`, `dream.select` (ties → incumbent) |
| Policy-development agent revises code from replay feedback, M versions | `dream-rsi:policy-developer` subagent with `prompts/policy_development.md` (Listing 2) + `feedback.md` |
| App. B.1 exploration prompt (read all history, learn from failures, avoid local optimum, write proposal + program) | `prompts/exploration.md` (Listing 1, variables substituted per cell; `direction_guidance` empty by default per §5.1) |
| App. B.2: `OptimalPolicy(LLMDesignedMethod).solve(question, budget)`, `question.*` API, `beta` knob, `plan_grid → GridPlan`, beta sweep `pareto.reward = auc − λ·penalty`, execution traces, live manifests | `policy_api.py`, `question.py`, `observation_signal.py`, `dream.py` sweep + `policy_execution_traces.jsonl`, `live_cycle_manifest.json` |
| §4 initial policy = parallel refining (W workspaces, each refining its own trajectory) | `templates/policy_baseline.py` |
| §4 cost = cumulative discovery-agent calls | `state.json.cost`, `dreamrsi report` cost split |

## PAPER-GAPs (choices the paper leaves open)
β1/β2 (defaults 0.01/0.005 for O(1) scores; `score_scale`), M (3), tie-break (incumbent), workspace
snapshot (file copy of parent dir), feedback rendering, `candidates_per_revision` extension (default 1).
