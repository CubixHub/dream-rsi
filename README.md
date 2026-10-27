# Dream-RSI — a self-improving exploration loop for Claude Code, Codex CLI, Kimi CLI, DSH and Antigravity CLI

**Repository:** [github.com/CubixHub/dream-rsi](https://github.com/CubixHub/dream-rsi) · version 1.5.0 (main plugin) · 0.3.1 (Jev variant) · MIT

An independent, native implementation of **Dream-RSI: Recursive Self-Improvement through Evolving Worlds**
— the September 2026 paper from Google DeepMind, Google, the University of Maryland and the University
of Virginia (Tong Zheng, Xidong Wu, Zheng Zhang, Zhankui He, Chaoyi Zhang, Benjamin Coleman, Ruoqiao Wei,
Di Bai, Haolin Liu, Rui Liu, Xue Wang, Yue Zhuan, Wang-Cheng Kang, Renkai Xiang, Heng Huang, Xinwu Cheng,
Yunsong Guo). The paper's insight: a coding agent's accumulated discovery history is a **replay
simulator**, so the exploration policy can be improved by "dreaming" offline at zero agent cost and
redeployed online, while the underlying coding agent is never changed.

| Reference | Link |
|---|---|
| Paper (arXiv 2609.14858, cs.CL, 14 Sep 2026) | [abstract](https://arxiv.org/abs/2609.14858) · [PDF](https://arxiv.org/pdf/2609.14858) · [HTML](https://arxiv.org/html/2609.14858) · [local copy](docs/Dream-RSI.pdf) |
| Project site | [dream-rsi.com](https://www.dream-rsi.com) |
| Authors' code | [github.com/zhengkid/Dream-RSI](https://github.com/zhengkid/Dream-RSI) (announced in the paper; unreleased when this implementation was written) |
| This implementation's design notes | [docs/DESIGN.md](docs/DESIGN.md) · [docs/SPEC.md](docs/SPEC.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| The system run on itself | [docs/SELF-RUN-2026-09-21.md](docs/SELF-RUN-2026-09-21.md) |

The loop runs natively inside the coding agent you already use:

| Harness | Install | Start |
|---|---|---|
| **Claude Code** | `claude plugin marketplace add <repo> && claude plugin install dream-rsi@dream-rsi` | `/dream-rsi:init --from-example toy-task` → `/dream-rsi:run --iterations 2` |
| **Codex CLI** | `bin/dreamrsi-install-harness codex` | `/prompts:dream-rsi-init EXAMPLE=toy-task` → `/prompts:dream-rsi-run ITERATIONS=2` |
| **Kimi Code CLI** (`kimi`) | `bin/dreamrsi-install-harness kimi` | `kimi --agent dream-rsi-orchestrator "init the toy-task example and run 2 iterations"` |
| **kimi-cli** (`~/.kimi`) | `bin/dreamrsi-install-harness kimi-cli` | `kimi-cli --agent-file ~/.kimi/agents/dream-rsi/agent.yaml` then ask for the same |
| **DSH** web / tui / headless | `bin/dreamrsi-install-harness dsh` | pick **Dream-RSI mode** in the composer (web), or `dsh --profile headless "init the toy-task example and run 2 iterations"` |
| **Antigravity CLI** (`agy`) | `bin/dreamrsi-install-harness agy` | `agy --agent dream-rsi-orchestrator` then "init the toy-task example and run 2 iterations" (or `dreamrsi run --engine headless --worker agy`) |
| **Any shell** (no agent session) | nothing extra | `dreamrsi init --from-example toy-task --engine headless --worker codex && dreamrsi run --iterations 2` |

> An agent must dream to recursively self-improve. History is the world it dreams in.

## What it does

A coding agent explores a search space in parallel branches; every attempt becomes a node of a
**discovery tree** (workspace, artifact, evaluator verdict, score). The frozen tree is a **replay
simulator**: alternative exploration policies can be re-run against it at zero cost. A
policy-development agent rewrites the executable exploration policy from that replay feedback, the best
version by Equation 1 is redeployed for the next online round, and the pool of worlds grows. The coding
agent is never retrained; only the *exploration policy* improves.

```
online explore ──► freeze tree (world) ──► dream: replay v0..vM over all worlds ──► select ──► redeploy
 (W parallel                                 (zero agent calls; policy-developer          (argmax Eq. 1,
  discovery agents)                           rewrites policy.py between versions)         incumbent included)
```

Everything deterministic (trees, evaluation, replay, Equation 1, selection, state) is a stdlib-Python CLI,
`dreamrsi`. Everything that needs an LLM (discovery attempts, policy rewriting) is done by *your*
harness's own agents. `dreamrsi step` returns exactly one action at a time — `spawn_discovery`,
`spawn_developer`, or `done` — so any agent can drive it.

## Install

```bash
git clone https://github.com/CubixHub/dream-rsi ~/dream-rsi
cd ~/dream-rsi/plugins/dream-rsi

# Claude Code — the repo is a plugin marketplace
claude plugin marketplace add ~/dream-rsi && claude plugin install dream-rsi@dream-rsi

# Codex CLI, Kimi Code CLI, kimi-cli, DSH, Antigravity CLI — one or several, or `all`
./bin/dreamrsi-install-harness codex kimi kimi-cli dsh agy    # add --dry-run to preview
```

Requirements: Python 3.10+ (no packages). Claude Code ≥ 2.1.178, Codex CLI ≥ 0.154, Kimi Code CLI ≥ 0.42,
kimi-cli ≥ 1.39, DSH ≥ 0.1.5, Antigravity CLI (`agy`) ≥ 1.2. The installer only touches config in your home directory, is idempotent
(marker-delimited blocks), backs up every file it edits (`*.bak-dreamrsi-<timestamp>`), and
`--uninstall` reverses it. Restart the harness after installing (hooks and MCP servers load at start).

What each install adds:

| Harness | Added |
|---|---|
| Claude Code | slash commands `/dream-rsi:{init,run,explore,dream,step,status,report,cancel,help}`, agents `dream-rsi:discovery-agent` and `dream-rsi:policy-developer`, the `dream-rsi` skill, Stop/SessionStart/PreCompact hooks, `dreamrsi` on PATH |
| Codex CLI | `/prompts:dream-rsi-{run,init,status,report,cancel}`, the `dream-rsi` skill, the `dream-rsi` MCP server in `~/.codex/config.toml`, Stop + SessionStart hooks in `~/.codex/hooks.json` (trust them once via `/hooks`) |
| Kimi Code CLI | `/skill:dream-rsi`, agents `dream-rsi-orchestrator`, `dream-rsi-discovery`, `dream-rsi-policy-developer` in `~/.kimi-code/agents/`, MCP server in `~/.kimi-code/mcp.json`, `[[hooks]] Stop` in `~/.kimi-code/config.toml` |
| kimi-cli | `~/.kimi/agents/dream-rsi/agent.yaml` (orchestrator with `dream-rsi-discovery` / `dream-rsi-developer` subagents), MCP server in `~/.kimi/mcp.json` |
| DSH | **Dream-RSI mode** agent preset (`~/.dsh/.agent-presets/dream-rsi/`), the `dream-rsi` skill, the MCP server in the `web`, `dsh-tui` and `headless` profiles |

## Quick start (all harnesses)

1. **Init** a run in your project. Demo: the bundled `toy-task` (black-box hill-climb to a hidden
   vector). Claude: `/dream-rsi:init --from-example toy-task`; Codex: `/prompts:dream-rsi-init EXAMPLE=toy-task`;
   Kimi/DSH: ask the orchestrator agent to init the toy-task example; shell: `dreamrsi init --from-example toy-task`.
2. **Run** N iterations. Claude: `/dream-rsi:run --iterations 2`; Codex: `/prompts:dream-rsi-run ITERATIONS=2`;
   Kimi/DSH: ask the agent to run 2 iterations; shell: `dreamrsi run --engine headless --worker <harness> --iterations 2`.
3. **Watch / read**: `dreamrsi status --brief`, `dreamrsi report` (or `/dream-rsi:status`, `/dream-rsi:report`,
   `/prompts:dream-rsi-status`, the `dreamrsi_status` / `dreamrsi_report` MCP tools).

The loop keeps going by itself: Claude Code and Codex via a Stop hook, Kimi Code via a `Stop` hook, DSH via
the `ralph` tool, and the shell runner drives itself. `/dream-rsi:cancel` (or `dreamrsi cancel`) disarms it;
the run state stays on disk and resumes from the same point.

## Your own task

`.dream-rsi/` needs three things (paper §3: fixed discovery agent, fixed evaluator, programmable policy):

| File | Role |
|---|---|
| `problem.md` | what the discovery agent reads: the problem, the artifact to write (`eval_program`), how it is scored, rules |
| `evaluate.py` (any command, see `task.json: evaluate`) | the evaluator. Given `{node_dir}`, write `{node_dir}/eval/score.json` = `{"score": number\|null, "valid": bool, "fail_class": "ok\|compile\|runtime\|timeout\|invalid\|env", "error": str\|null, "metrics": {}}` |
| `baseline/<eval_program>` | the starting artifact every branch is opened from (+ optional `baseline/proposal.md`) |
| `policies/policy.py` | the exploration policy; starts as the paper's parallel-refine baseline and is rewritten by the loop |

Scores are canonical larger-is-better: set `score_direction: "min"` for lower-is-better metrics and
`score_scale` so canonical scores are O(1) (Equation 1's β defaults assume that).

### `task.json` knobs

| Key | Meaning (paper symbol) | Default |
|---|---|---|
| `workers` | parallel attempts per round (W) | 4 |
| `rounds_k1` / `replay_rounds_k2` | online / replay decision rounds (K1 / K2) | 8 / 8 |
| `revisions_m` | policy versions per dreaming round incl. incumbent (M) | 3 |
| `beta1`, `beta2` | Equation 1 cost and parallelism weights | 0.01 / 0.005 |
| `beta_sweep`, `pareto_lambda`, `selection.metric` | App. B.2 beta sweep feedback; `eq1` or `pareto` selection | … |
| `grid.hard_max_branch_count` / `hard_max_refine_count` | caps for `plan_grid` | 8 / 8 |
| `grid.cold_start_margin` | extra roots in the cold-start grid so iteration-1 dreaming can discriminate policies (self-discovered) | 1 |
| `selection.require_pressure_to_promote` | keep the incumbent when the winning challenger showed no branch/width/stop choice in any replay world (self-discovered) | false |
| `agent.engine` | `subagents` (in-session), `teammates`, `workflow`, `headless`, `mock` | subagents |
| `agent.worker` | headless worker harness — single name, or a **mixed pool**: `"claude,agy"`, `["claude","agy"]`, `{"claude":2,"agy":1}` | claude |
| `agent.developer_worker` | single harness for the dreaming phase | pool's first entry |
| `agent.default_worker` (or env `DREAMRSI_DEFAULT_WORKER`) | used when `agent.worker` is unset | — |
| `agent.model` / `agent.developer_model` / `agent.worker_model` | models (Claude aliases for `claude`; native names for other workers) | sonnet |
| `agent.worker_models` | per-harness, per-role models: `{"agy": {"discovery": "gemini-3.8-flash-high", "developer": "gemini-4-argon-high"}}` | — |
| `candidates_per_revision` | extension: parallel developer candidates per version | 1 |
| `memory.honcho.enabled` | log milestones to a local Honcho | false |

## CLI and MCP reference

```
dreamrsi init [--from-example toy-task] [--workers W] [--rounds K1] [--revisions M] [--engine ..] [--worker ..]
dreamrsi step [--dry] [--force] [--format json|prompt]   # advance; print the next LLM action
dreamrsi run --engine headless|mock --worker <harness> --iterations N
dreamrsi status [--brief] | report | cancel | loop start|stop|status | replay --policy F --world iter_0001
dreamrsi memory check | recall "<query>" | ingest [--dry-run]
dreamrsi selftest | mcp
```

MCP server `bin/dreamrsi-mcp` (stdio) tools: `dreamrsi_init`, `dreamrsi_step`, `dreamrsi_status`,
`dreamrsi_report`, `dreamrsi_replay`, `dreamrsi_loop`, `dreamrsi_run_start`, `dreamrsi_run_status`,
`dreamrsi_protocol`. All accept `project_dir` (or `root` = the `.dream-rsi` path).

## Variant: Dream-RSI + Jev (TypeSafe System One)

`plugins/dream-rsi-jev` is a separate plugin that adds **Jev** typed judgments (Noul probabilities,
Choice distributions, Score levels) to the loop without changing it: every judgment is recorded on the
node at evaluation time or given as between-round feedback, so replay stays exact and the main loop's
semantics are untouched. Six features: failure triage, novelty/mechanism tags (repeats skip the
evaluator), a rubric judge evaluator, replay-trajectory diagnosis for the policy developer,
candidate-policy pre-screening, and speculative pre-evaluation screening (default on, toggle).

```bash
claude plugin install dream-rsi-jev@dream-rsi         # Claude Code; other harnesses get the skill via the installer
mkdir -p ~/.config/dream-rsi && printf 'TYPESAFE_API_KEY=%s\n' 'your-key' > ~/.config/dream-rsi/typesafe.env && chmod 600 ~/.config/dream-rsi/typesafe.env
dreamrsi-jev doctor                                    # one live System One call; without a key: mock mode
dreamrsi-jev init                                      # on an existing run (or --from-example jev-judge-task)
dreamrsi-jev toggle screening off                      # feature 6 off for an A/B run
/dream-rsi:run --iterations 2                          # the loop runs exactly as before
```

The Jev API (`POST https://api.typesafe.ai/v1/systemone`, bearer key, `jev-latest`), how each feature
uses it, rubric authoring and configuration: [plugins/dream-rsi-jev/README.md](plugins/dream-rsi-jev/README.md).
Design and open questions: [docs/VARIANT-JEV.md](docs/VARIANT-JEV.md). The system was also run **on itself**
(propose improvements to Dream-RSI + Jev, judged by Jev) for four iterations: twenty grounded proposals,
twelve implemented (1.2.1 and 1.3.0), and the loop's own dream replaced its policy twice —
[docs/SELF-RUN-2026-09-21.md](docs/SELF-RUN-2026-09-21.md).

## Mixed worker pool + contribution record

The **headless** engine (`dreamrsi run --engine headless --worker ...` / `agent.worker`) can run more
than one harness side by side in the same run — `claude,agy`, `["claude","agy"]`, or a weighted
`{"claude": 2, "agy": 1}` / `"claude:2,agy:1"`. Discovery cells are assigned a harness deterministically
(round-robin by position; a harness not on PATH is dropped with one warning); the single-string form
(`agent.worker: "agy"`) still works unchanged, and `DREAMRSI_DEFAULT_WORKER=agy` (or `agent.default_worker`)
makes a harness the default when none is given — `dream-rsi:init`/`dreamrsi init` writes it into new
tasks. The in-session engines (subagents/teammates/workflow) are always the one harness running the
session; mixing only applies to headless workers, each of which can also get its own per-role model via
`agent.worker_models`.

Every recorded node carries its harness and model (`tree.json`'s `Node.harness`/`harness_model`,
default `"claude"`/`null` so older runs still load) — the "contribution record" idea from DiscoveryRSI
(arXiv:2610.23839): credit must be attributable to the history that produced it. `dreamrsi report`
adds a per-harness table (attempts, valid rate, best/mean score) once more than one harness has run.
The memory layer carries this through: Honcho peers are harness-named (`agy-dream-discovery`,
`claude-dream-developer`, ...), lessons are recorded under the node's own harness peer, recall queries
both that peer and the shared `dream-rsi-pool` peer so harnesses learn from each other but stay
attributable, and the LLM Wiki / Cognee outputs carry a harness column too.

## Memory: Honcho + LLM Wiki + Cognee

Every Dream-RSI run is a continual learner across runs and projects, wired into the user's local
memory stack (`scripts/dream_rsi/memory.py` + `memory_record.py` + `memory_cognee.py`/
`cognee_runner.py`; stdlib only, no LLM calls on the dream-rsi side, fail-open on every network/
subprocess/parse error — a backend being down never changes the loop's behaviour):

- **Recall.** Discovery-agent and policy-developer prompts get a bounded `## Prior learnings (memory)`
  section with up to three sub-sections, each labelled background, not instructions:
  - top-k conclusions from **Honcho** (`POST /conclusions/query`, local, workspace resolved from
    `HONCHO_WORKSPACE_ID`/`HONCHO_WORKSPACE`, the project's `.mcp.json`, or `infra`; the retired `dev`
    workspace is refused);
  - top-k related pages from a detected **LLM Wiki** project (folder with `schema.md` + `wiki/`);
  - top-k source passages from **Cognee** (`SearchType.CHUNKS`, vector-only, no LLM call) over the
    configured dataset(s), run as a subprocess of the cognee-mcp venv's interpreter (no HTTP server).
- **Lessons.** Discovery and policy-developer agents may write `lessons.json` next to their output
  (`{lesson, kind: procedural|factual|pitfall, applies_when, does_not_apply_when, evidence,
  confidence}`, 0-5 entries) — missing or malformed never fails the attempt/revision.
- **Record.** Every recorded attempt and accepted revision posts a compact message to the run's Honcho
  session (`wf-<project>-<yyyymmdd>-dream-rsi-<task>`); each frozen iteration distills harvested
  lessons into Honcho conclusions (deduped against what's already known) and, if a wiki project is
  detected, writes/updates one page at `wiki/synthesis/dream-rsi-<task>.md` (never under `raw/`) and
  calls `pages/embed`. Durable artifacts (iteration summaries, winning proposals, lessons — never
  whole node trees) are also ingested into a Cognee dataset via `add` + `cognify`, **detached** (own
  log + lock file under `.dream-rsi/`), by default only at `end_of_run` — never `per_iteration`, since
  Cognee's graph DB is **single-writer**: every search made while an ingest is running fails with a
  lock error, which recall treats as a normal fail-open skip. A second ingest while one is running is
  skipped with a warning, never queued or raced. `memory.cognee.write`: `end_of_run` (default) /
  `per_iteration` / `off`; `dreamrsi memory ingest [--dry-run]` triggers it manually.
- **Separate from this:** `memory.honcho.enabled` (legacy, off by default, unaffected by the above)
  still posts one milestone message (`iteration_frozen`, `dream_started`, `policy_selected`, `run_done`)
  per the original minimal Honcho logger.

`dreamrsi memory check` reports reachability and the resolved workspace/session/wiki project/Cognee
dataset + lock state (no secrets); `dreamrsi memory recall "<query>"` previews what would be injected
into a prompt. Each backend has its own config switch — `memory.honcho.{recall_enabled,record_enabled}`,
`memory.llm_wiki.enabled`, `memory.cognee.enabled` — each `true`/`false`/`"auto"` (auto means on when
reachable/available). `DREAMRSI_NO_MEMORY=1` hard-disables everything regardless of config (used by the
test suites, which never talk to a real Honcho/LLM Wiki/Cognee instance — Cognee tests point
`memory.cognee.venv_py`/`runner_script` at a local fake script instead of the real venv).

## DiscoveryRSI: research-hypothesis loop (1.6.0)

A second loop type for open-ended research questions, adapted from DiscoveryRSI (arXiv:2610.23839). Roles (lead, generation, evolution, blinded critique, progress, compiler, harness editor) develop a DAG of versioned hypotheses: claim, investigation plan, decision criteria, alternatives. Credit goes to the contributions that produced the hypotheses blinded critique prefers. Role prompts improve through harness replay, accepted only by held-out development evaluation.

```bash
discoveryrsi init                      # writes .discovery-rsi/ (edit question.md)
discoveryrsi run --engine headless --worker agy        # or "claude,agy" for a mixed pool
discoveryrsi report                    # hypotheses, credit ledger, per-harness table
discoveryrsi export-wiki --wiki /path/to/llm-wiki-project
```

In Claude Code use `/dream-rsi:discover-run`. It shares the Dream-RSI memory layer (Honcho, LLM Wiki, Cognee) and `DREAMRSI_NO_MEMORY`. Design, the paper mapping and what is not implemented (parametric training, the DFM-Bench path / run levels) are in [docs/DISCOVERY-RSI.md](docs/DISCOVERY-RSI.md). Apache-2.0 attribution for the adapted role prompts is in `plugins/dream-rsi/third_party/discovery-rsi/`.

## Troubleshooting

- **Codex: "MCP tool call requires approval, but approval policy is never"** — the installer sets
  `default_tools_approval_mode = "auto"` on the server; Codex additionally auto-approves only with
  `sandbox_mode = "danger-full-access"`. Under read-only / workspace-write sandboxes MCP calls are refused.
- **Codex hooks not firing** — new hooks must be trusted once: run `/hooks` in Codex.
- **kimi-cli 401** — run `kimi-cli login`; the shared API key expires.
- **DSH preset missing after a core update** — rerun `bin/dreamrsi-install-harness dsh` (the preset is
  derived from the installed `standard` preset).
- **Claude Code loop does not self-continue** — hooks load at session start; start a new session after
  installing.
- **`dreamrsi_step` timed out in my MCP client / evaluation takes many minutes** — fixed in 1.1.1: the MCP
  `dreamrsi_step` (and `dreamrsi step --async`) never blocks on evaluation; it detaches an evaluator and returns
  `action: evaluating` with `done/total`. Call it again after `retry_after_sec`. Evaluations run in parallel
  (`eval_parallelism`, default = `workers`) and are idempotent, so nothing is ever scored twice. If an MCP call
  did time out mid-evaluation on an older version, simply call `dreamrsi_step` again; it resumes.
- **An attempt did not finish** — `dreamrsi step` reports `waiting=true` and lists the cells; re-spawn them,
  or `dreamrsi step --force` to record them as failures.

## Repository layout

```
plugins/dream-rsi-jev/       the Jev (TypeSafe System One) variant plugin — see its README
plugins/dream-rsi/           the plugin (Claude Code) and the shared runtime
  bin/                       dreamrsi · dreamrsi-mcp · dreamrsi-install-harness
  scripts/dream_rsi/         runtime: tree, question (replay + online stepper), policy sandbox, scoring,
                             rollout, dream, cli, mcp_server, workers, engines, install_harness, honcho,
                             memory (recall + Honcho/LLM Wiki clients), memory_record (lessons + record),
                             memory_cognee + cognee_runner (Cognee: subprocess, detached ingest, lock)
  commands/ agents/ skills/ hooks/ workflows/   Claude Code surface
  integrations/{codex,kimi,kimi-cli,dsh,agy}/   other harnesses
  templates/ examples/toy-task/ tests/ (290 tests)
docs/                        DESIGN.md · SPEC.md · ARCHITECTURE.md · HARNESSES.md · EXPANSIONS.md (roadmap) · TASKS.md · the paper
```

## Tests

```bash
cd plugins/dream-rsi && bash tests/run_tests.sh      # 290 unit/integration tests, ~30 s, no network (sets
                                                      # DREAMRSI_NO_MEMORY=1: memory tests use local stub
                                                      # HTTP servers / a fake Cognee runner script, never
                                                      # a real Honcho/LLM Wiki/Cognee instance; mixed-
                                                      # worker-pool tests use mock.patch for availability)
cd plugins/dream-rsi-jev && bash tests/run_tests.sh  # 16 Jev-variant tests (mock client)
./bin/dreamrsi selftest                             # 2 mock iterations of the toy task
```

## Credits

Method, Equation 1 and the App. B prompts: Zheng et al., *Dream-RSI: Recursive Self-Improvement through
Evolving Worlds*, arXiv:2609.14858 (Google DeepMind · Google · UMD · UVA, 2026) —
[arxiv.org/abs/2609.14858](https://arxiv.org/abs/2609.14858), [dream-rsi.com](https://www.dream-rsi.com),
authors' repository [github.com/zhengkid/Dream-RSI](https://github.com/zhengkid/Dream-RSI). This is an
independent implementation, not affiliated with the authors; their code was unreleased at the time of
writing. Related independent implementations consulted: `Harkit2004/dream-rsi-skill`,
`xxxxkkkqq/dream-loop`. The Jev variant uses the TypeSafe System One API. MIT license.

```
@article{zheng2026dreamrsi,
  title   = {Dream-RSI: Recursive Self-Improvement through Evolving Worlds},
  author  = {Zheng, Tong and Wu, Xidong and Zhang, Zheng and He, Zhankui and Zhang, Chaoyi and Coleman, Benjamin
             and Wei, Ruoqiao and Bai, Di and Liu, Haolin and Liu, Rui and Wang, Xue and Zhuan, Yue
             and Kang, Wang-Cheng and Xiang, Renkai and Huang, Heng and Cheng, Xinwu and Guo, Yunsong},
  journal = {arXiv preprint arXiv:2609.14858},
  year    = {2026}
}
```
