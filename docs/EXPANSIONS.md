# Dream-RSI expansions — design and specification

Status: proposals (2026-09-21). Nothing here is implemented unless marked. Each expansion is written to
the same standard as [SPEC.md](SPEC.md): normative wording, data-model deltas, CLI/MCP deltas, failure
modes, acceptance tests, and an effort estimate. Priorities: **P0** (asked for), **P1** (high value, low
risk), **P2** (valuable, larger), **P3** (research).

| # | Expansion | Priority | Effort | Depends on |
|---|---|---|---|---|
| E1 | Multi-harness cooperative execution (job queue, claims, leases, coordinator lock) | P0 | ~1 day | — |
| E2 | Policy population: parallel developer candidates per revision | P1 | ~0.5 day | E1 (claims) |
| E3 | Per-session loop markers and multi-session hooks | P1 | ~0.25 day | — |
| E4 | Per-worker accounting and reporting | P1 | ~0.25 day | E1 |
| E5 | Cross-machine workers (Tailscale fleet) | P2 | ~1 day | E1, E4 |
| E6 | Persistent teammates engine (Claude agent teams) | P2 | ~0.5 day | — |
| E7 | Honcho as coordination bus for multi-harness runs | P2 | ~0.5 day | E1 |
| E8 | Paper task library (Lasso, circle packing, sum-difference, autocorrelation, KernelBench) | P2 | ~2 days | — |
| E9 | Recursive Fixed Exploration baseline and benchmark report | P1 | ~0.5 day | E8 optional |
| E10 | Direction provider (opt-in semantic guidance per branch) | P2 | ~0.5 day | — |
| E11 | Policy library and cross-task transfer | P3 | ~1 day | E8 |
| E12 | Replay pool management (weighting, pruning, per-task pools) | P2 | ~0.5 day | — |
| E13 | Budget and cost controls (tokens, USD, wall clock, per-harness caps) | P1 | ~0.5 day | E4 |
| E14 | Evaluator sandboxing (containers / dlbox) | P2 | ~1 day | — |
| E15 | Live dashboard artifact | P2 | ~0.5 day | E4 |
| E16 | Knowledge capture: Cognee ingestion and LLM Wiki run pages | P2 | ~0.5 day | — |
| E17 | β1/β2 auto-scaling and score normalization | P3 | ~0.5 day | — |
| E18 | Hardening: crash-consistency audit, fuzzing the policy sandbox | P1 | ~0.5 day | — |

---

## E1. Multi-harness cooperative execution (P0)

### Goal
Several harnesses (Claude Code, Codex CLI, Kimi, DSH, headless workers on the same machine) run the
**same** `.dream-rsi/` run concurrently, each picking up the next available job and continuing, with no
duplicated work, no lost updates, and the paper's round/batch semantics preserved.

### Why the model allows it
The unit of LLM work is already an independent, file-defined job: one attempt (cell) with its own
`node_dir` + `PROMPT.md`, or one developer candidate with its own `PROMPT.md` + output path. The tree
records outcomes, not producers. Rounds are barriers: a round is complete when every cell in its batch
has a recorded node. Nothing in Equation 1, replay or selection cares who produced a node.

### What breaks today
1. `dreamrsi step` hands the whole batch to every caller → duplicated attempts in the same `node_dir`.
2. No mutual exclusion around state advancement → double evaluation / double dream start.
3. `loop.local.json` holds one session id → only one harness self-continues (see E3).
4. Sequential developer revisions leave other harnesses idle during dreaming (see E2).

### Design

**Job model.** A *job* is one of:
- `attempt` — `{cell, node_dir, prompt_file, iteration, round}` from `pending_batch.json`;
- `candidate` — `{version, prompt_file, output_file}` from the dream phase (E2 makes several per version);
- `advance` — run the coordinator step (bookkeeping only; short).

**Claims and leases.** A worker claims a job by creating `<job_dir>/CLAIM.json` with `O_CREAT|O_EXCL`
(atomic on local FS and on NFS/SSHFS for create-exclusive):
```jsonc
{"worker": "codex@mac-01", "harness": "codex", "pid": 1234, "claimed_at": "...", "lease_sec": 1800,
 "heartbeat_at": "...", "attempt_no": 1}
```
`<job_dir>` is `node_dir` for attempts and `dreams/iter_t/vN/candidate_k/` for candidates. A claim is
**stale** when `now > heartbeat_at + lease_sec`. Stale claims are reclaimable: the reclaimer renames
`CLAIM.json` → `CLAIM.stale.<n>.json`, resets the workspace (re-copy parent, delete partial outputs),
and creates a fresh claim with `attempt_no + 1`. Optional `dreamrsi heartbeat <job>` refreshes
`heartbeat_at` for long attempts (the headless engine does this automatically every 60 s).

**Completion.** An attempt is complete when `AGENT_DONE` exists (or the artifact changed, S5 rule) and
`eval/score.json` exists. **Evaluate on completion**: the worker that finishes an attempt runs
`dreamrsi evaluate <cell>` immediately (idempotent: skips if `eval/score.json` exists and its
`artifact_hash` matches). Evaluation therefore runs in parallel across workers and the coordinator lock is
never held during evaluation. A candidate is complete when its output file exists.

**Coordinator lock.** All state-advancing operations (record a round, plan the next batch, freeze,
start dream, accept version, select, advance iteration) run inside `with_lock(".dream-rsi/LOCK")`:
an `O_EXCL` lock file containing `{owner, pid, acquired_at, ttl_sec: 120}`; expired locks are broken
with a log entry. `dreamrsi step` acquires it (non-blocking, `--wait N` to wait); if held, returns
`{"action": "busy", "owner": ..., "retry_after_sec": 5}`.

**The `work` command (the job-queue entry point).**
```
dreamrsi work --worker <id> [--harness codex|kimi|dsh|claude] [--max-jobs N] [--wait-sec S] [--format json|prompt]
```
Algorithm (each call returns exactly one thing):
1. Scan claimable jobs (unclaimed or stale) in the current phase. If any → claim up to `max-jobs`
   (default 1) and return `{"action": "attempt"|"candidate", "jobs": [...]}`.
2. Else if the phase's barrier is satisfied (all batch cells complete / all candidates present) → acquire
   the coordinator lock and run the same advancement as `step`; release; go to 1.
3. Else return `{"action": "wait", "reason": "3 of 4 cells claimed by others", "retry_after_sec": S}`.
   With `--wait-sec S`, block up to S seconds polling before returning `wait`.
4. If the run is `done` → `{"action": "done"}`.
`dreamrsi step` remains for single-orchestrator use; internally both share `advance()`.

**Operator protocol (multi-harness).** Every harness runs the same loop:
```
loop { r = dreamrsi work --worker <me>;
       attempt   → do the attempt(s) with my own agents (as today); then `dreamrsi evaluate <cell>`; 
       candidate → write the module(s);
       wait      → sleep retry_after_sec (or let the Stop hook re-fire);
       done      → report }
```
The harness-specific commands/agents (`/dream-rsi:run`, `/prompts:dream-rsi-run`, Kimi orchestrator,
DSH mode) get a `--cooperative` (or `MODE=cooperative`) switch that uses `work` instead of `step`.
The MCP server gains `dreamrsi_work` and `dreamrsi_evaluate`.

**Worker identity and node metadata.** Each node records `producer: {"worker": ..., "harness": ...,
"model": ...}` (new `Node` field, default null) and `tags += ["harness:<name>"]`. `Question.meta(cell).tags`
therefore exposes the harness to the policy (prefix-safe; it is structural, not an outcome). Task config
`policy_sees_harness: false` (default) strips it if the user wants strict exchangeability.

**Round barrier and stragglers.** A round completes only when all cells are complete. `task.json`
gains `straggler_policy`: `"wait"` (default), or `{"after_sec": N, "action": "reclaim"|"fail"}` —
after N seconds past the batch's issue time a straggler is reclaimed (E1 lease path) or recorded as
`fail_class: "timeout"` so the round can close.

### Data-model deltas
- `pending_batch.json.detail[i]` += `claim` (mirror of CLAIM.json for readers), `evaluated: bool`.
- `Node` += `producer` (nullable dict).
- New files: `<job_dir>/CLAIM.json`, `.dream-rsi/LOCK`, `.dream-rsi/workers/<worker>.json` (last seen,
  jobs done, cost — feeds E4).
- `state.json` += `mode: "single"|"cooperative"`.

### CLI / MCP deltas
`dreamrsi work`, `dreamrsi evaluate <cell>`, `dreamrsi heartbeat <job>`, `dreamrsi claims [--stale]`,
`dreamrsi step --wait N`; MCP tools `dreamrsi_work`, `dreamrsi_evaluate`.

### Failure modes
| Failure | Handling |
|---|---|
| Worker dies mid-attempt | lease expires → reclaimed with fresh workspace; `attempt_no` increments; old partial kept as `CLAIM.stale.*` for forensics |
| Two workers claim simultaneously | `O_EXCL` guarantees one winner; loser rescans |
| Coordinator dies holding LOCK | TTL expiry → next `work` breaks the lock; `advance()` is idempotent (S9) so a half-done advance is safe to redo |
| Clock skew across machines | leases use the claimer's clock in the file plus the reader's `now`; keep `lease_sec` ≥ 10× expected skew; document |
| Network FS without O_EXCL semantics | detect at init (`dreamrsi doctor` creates/collides a probe file); refuse cooperative mode with a clear error |
| Same worker id from two processes | `pid` recorded; `dreamrsi work` refuses if a live claim from the same id exists on another pid |

### Acceptance tests
1. Two `mock` workers (`dreamrsi run --engine mock --worker-id a|b --cooperative`) against one run dir
   complete 2 iterations with every cell produced exactly once (assert one `CLAIM.json` per node, no
   `CLAIM.stale`, tree has W×K1 nodes per iteration).
2. Kill worker `a` mid-attempt (SIGKILL) → after `lease_sec` worker `b` reclaims and finishes; the node's
   `producer.worker == "b"` and `attempt_no == 2`.
3. 8 concurrent `dreamrsi work` processes hammering one run with an empty batch never corrupt
   `state.json` / `tree.json` (JSON always parses; monotone round counter).
4. Real: Claude Code session + `dreamrsi run --worker codex --cooperative` share the toy task; report shows
   nodes from both producers.

---

## E2. Policy population: parallel developer candidates (P1)

**Goal.** Use idle harnesses during dreaming and improve the developer step: each revision `m` fans out
`candidates_per_revision = n` developer jobs (same feedback, different harness/model/seed); the best by
`V` (or pareto) becomes `v_{m+1}`; the others are archived with their scores and shown to the next
revision as "sibling attempts" (extra feedback, still prefix-safe).

**Spec.** Already partly implemented (`candidates_per_revision`, `accept_revision` picks the best). Add:
`candidate_diversity`: `"same"` (identical prompt), `"harness"` (one per registered harness, via E1 claims),
`"strategy"` (prompt suffixes: exploit-heavier / explore-heavier / recovery-heavier); candidate score table
in `feedback.md`; `selection.min_improvement` (a candidate must beat the incumbent by ≥ ε to replace it —
PAPER-GAP: ties keep incumbent today). Acceptance: mock developer with 3 candidate policies → `v1` is the
argmax, `feedback.md` of `v2` lists all three.

## E3. Per-session loop markers (P1)

Replace `loop.local.json` with `.dream-rsi/loops/<session_id>.json` (or `<harness>-<session>`).
Hooks (Claude, Codex, Kimi) look up their own session's marker; `dreamrsi loop start` writes one per
caller; `cancel --all` removes all. `status` lists armed sessions. Acceptance: two Stop-hook invocations
with different session ids both block; cancelling one leaves the other armed.

## E4. Per-worker accounting and reporting (P1)

Aggregate `agent_result.json` (already written per attempt) and candidate results into
`.dream-rsi/workers/<worker>.json`: attempts, successes, mean score, best score, USD/tokens where
reported (Claude JSON has `total_cost_usd`; Codex `tokens used`; others null), wall time. `dreamrsi report`
adds a "By worker" table; Honcho milestone messages include the per-worker split. Acceptance: report from
the E1 test 4 shows two rows.

## E5. Cross-machine workers (P2)

Two options, both file-based:
- **Shared FS**: mount the project over SSHFS/NFS on Athena/Olympus/Troy (Tailscale); run
  `dreamrsi work --worker <host>` there with the local harness of that box. Requires E1 lease protocol
  (no `flock`). Add `dreamrsi doctor --cooperative` (O_EXCL probe, clock skew probe via file mtimes).
- **Remote worker adapter**: `agent.worker: "ssh"` with `agent.command` template
  `ssh <host> 'cd {project_dir} && dreamrsi work --worker {host} …'`; the run dir must still be shared.
Acceptance: one attempt produced on a remote host appears in the tree with `producer.worker == host`.

## E6. Persistent teammates engine (P2)

Claude agent teams: one named teammate per branch (`dream-worker-<b>`), spawned once and re-messaged
with each round's prompt (SendMessage), so a branch keeps its agent's memory in addition to the
filesystem history. Spec: `agent.engine: teammates`; the orchestrator maps cell→branch→teammate; a
teammate that has exited is respawned. Note the paper's context is the filesystem, so this is an
optimization, not a semantic change; record `producer.session` for auditability. Acceptance: in-session
run where round-2 prompts are delivered via SendMessage and nodes are recorded.

## E7. Honcho as coordination bus (P2)

For cooperative runs, mirror the job log into a Honcho session `wf-dream-rsi-<task>-<date>` with one
peer per worker (`observe_me: false`): claim / complete / advance messages, plus `create_conclusions` for
selections ("iter 3: v2 beat v0 by +0.12 because …"). Enables `chat` queries like "which harness produces
the best attempts on this task?". Spec: extend `honcho.py` MILESTONES with `job_claimed`, `job_done`,
`round_recorded`; `dreamrsi report --honcho` pulls the session summary. Fail-open as today.

## E8. Paper task library (P2)

Port the five paper domains as `examples/` tasks with real evaluators (adapting `xxxxkkkqq/dream-loop`'s
verifiers, Apache-2.0): Lasso path (sklearn timing + correctness gate), circle packing n∈{26,32},
sum–difference Γ(A), autocorrelation Φ₁, KernelBench (VGG16/LayerNorm/ConvDiv/ConvMax; needs CUDA).
Each: `problem.md`, `evaluate.py`, `baseline/`, `task.json` with `score_direction`, `score_scale`,
`eval_timeout_sec`; a `dreamrsi init --from-example <name>`. Acceptance: each evaluator scores the
baseline deterministically twice; `dreamrsi selftest --example <name>` with the mock engine completes.

## E9. Recursive Fixed Exploration baseline and benchmark report (P1)

The paper's controlled baseline keeps the policy fixed. Add `dreamrsi run --baseline rfe` (skips the
dream phase; same budgets) and `dreamrsi benchmark --iterations N --seeds k` that runs Dream-RSI and
RFE side by side and reports best-vs-budget curves and the paper's headline ratios (generations to reach a
target, discovery-agent calls). Acceptance: mock engine benchmark produces the table and a CSV.

## E10. Direction provider (P2, opt-in)

§5.1 found prompt-level guidance underperforms, so it stays off. Spec for those who want it: a
`directions` provider (`static` list, `llm` — one "direction proposer" call per new root that reads
history and emits distinct directions, or `policy` — `plan_grid` returns `GridPlan.directions`).
Directions appear as `meta(cell).tags` and `$direction_guidance` in the B.1 prompt. Acceptance: with
`directions.provider: static`, root prompts contain the assigned direction; with `none`, none do.

## E11. Policy library and cross-task transfer (P3)

Keep `policies/history/*` per task and a global `~/.dream-rsi/policy-library/` with each selected
policy's source, its `plan_grid`, mean V, task fingerprint (score scale, W, K1, evaluator name). New task
init can seed `policy.py` from the best library entry with a compatible fingerprint (`dreamrsi init
--policy-from library:best` or a path). Research question: does a policy learned on Lasso transfer to
packing? Acceptance: seed + replay works; report notes provenance.

## E12. Replay pool management (P2)

Today every frozen world is replayed by every version (cost = versions × worlds × betas). Add
`pool`: `max_worlds` (keep the most recent N), `weights` (`uniform` | `recency` | `size`) for `V^m`
(weighted mean), `exclude` list, and per-task pools when `history_dirs` points at other tasks. `dreamrsi
pool list|prune|weigh`. Acceptance: with `max_worlds: 2`, a third iteration replays only two worlds.

## E13. Budget and cost controls (P1)

`task.json: budget = {max_agent_calls, max_usd, max_wall_sec, per_worker: {...}}`. `step`/`work` refuse to
issue new jobs past a cap (returns `action: "budget_exhausted"` with the counters); the policy also sees
`question.budget_remaining` (bookkeeping only, per B.2). Honcho/report include burn-down. Acceptance:
mock run with `max_agent_calls: 5` stops after 5 attempts and freezes a partial world.

## E14. Evaluator sandboxing (P2)

Evaluators run user code and model-written artifacts. Add `evaluate_sandbox`: `"none"` (today),
`"subprocess-limits"` (rlimits + minimal env, like the policy runner), `"container"` (`docker run` /
OrbStack with the node dir mounted), or `"dlbox"` (dream-loop's Rust rootless sandbox on Linux hosts).
Acceptance: an artifact that tries to read outside `node_dir` fails under `container`; timing tests show
the overhead per evaluation.

## E15. Live dashboard artifact (P2)

A published Artifact (or local HTML) that reads `state.json`, `tree.json`, `dreams/*/score.json`,
`workers/*.json` and renders: per-iteration best-vs-baseline, batch timeline, per-worker throughput,
version scores per dream, and the current policy diff. `dreamrsi dashboard --serve` (local static server)
and, in Claude Code, `/dream-rsi:dashboard` publishing an artifact. Acceptance: renders the toy run.

## E16. Knowledge capture (P2)

On `run_done`: ingest `report.md`, the selected policies and their `feedback.md` into Cognee
(`dataset_name: dream-rsi-<task>`); write/update an LLM Wiki page "Dream-RSI run: <task>" with the
result table, the policy evolution summary, and links. Opt-in via `memory.cognee.enabled`,
`memory.llm_wiki.project`. Acceptance: after a mock run with both enabled, the wiki page exists and Cognee
`recall` returns the run summary.

## E17. β1/β2 auto-scaling (P3)

PAPER-GAP today: β1, β2 are absolute. Add `beta_mode: "relative"` where β1 is expressed as a fraction of
the baseline-to-world-best score range per world (so a 1 % penalty means the same on every task) and the
sweep reports sensitivity (rank stability of versions across a β grid). Acceptance: rank of mock policies
is invariant to `score_scale` under `relative`.

## E18. Hardening (P1)

- Crash-consistency audit of `advance()`: inject failures between each file write (fault-injection test)
  and assert a rerun converges to the same state.
- Fuzz the policy sandbox with generated modules (imports, recursion, memory bombs, sleeping) → all
  disqualified, none escape limits, harness never hangs.
- Property test: replay of a rollout's own recorded batches reproduces the tree (S5 determinism) for random
  synthetic worlds.
- `dreamrsi doctor`: Python version, harness binaries, evaluator smoke, O_EXCL probe, disk space.

---

## E19. Retest of evidence-free-tied candidates (P1, from the self-run)

When `selection.json.contention.evidence_free_tie` is true, the next dream cycle re-evaluates the recorded
`retest_recommended` versions (archived under `policies/history/`) against the new worlds alongside v0,
under `selection.retest_on_no_pressure` (default false) and `selection.max_retest` (1). Zero agent calls.
Acceptance: a candidate that tied at iteration 1 and wins at iteration 2's worlds is selected there.

## E20. Repairability-aware `branch_promising` (P2, from the self-run)

Pass optional `repairable_p` (from `metrics.jev.failure`) into `branch_promising`; a branch whose last
failure is judged repairable (p ≥ 0.5, confidence-gated) stays promising. Fallback to today's behaviour when
absent. Acceptance: unit test with a synthetic trajectory.

## E21. Confidence for yes/no judgments (P2, from the self-run)

Noul answers carry no confidence. For irreversible decisions (duplicate skip, speculative skip) use a
2-level Score ("no"/"yes") so the answer has a real confidence, and gate skips on it (`skip_min_confidence`,
0.5). Acceptance: below-threshold answers never skip; recorded fields carry the confidence.

## E22. Bounded retry of infrastructure-only worker failures (P3, from the self-run)

`agent.worker_retries` (default 0 until evidence justifies 1): retry `run_worker` only when the process
itself failed (timeout / not found) and no success marker exists, same prompt, no failure hint. Acceptance:
a simulated timeout followed by success records one node, not a `no_artifact`.

## Suggested order

E1 → E3 → E4 → E2 (this is the cooperative-harness feature end to end), then E13 and E18 (safety for
long runs), then E9 and E8 (paper reproduction), then E15/E16/E7 (visibility and memory), then E5, E6,
E10, E12, E14, E11, E17.
