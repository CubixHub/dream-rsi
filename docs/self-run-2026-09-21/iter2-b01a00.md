<!-- Dream-RSI self-run 2026-09-21 · iteration 2 · cell b01a00 · judge score 0.897556 · fail_class ok -->

# Proposal

# Proposal (b01a00, iter 2)

**Mechanism.** Bounded, marker-gated retry of a single failed worker invocation inside
`workers.py::run_worker` (called from `engines.py::HeadlessEngine._run`, lines 98-101), fired only
when the subprocess call itself never produced any evidence of work — not when the agent ran to
completion and simply chose not to. New `agent.worker_retries` (default 1) / `agent.worker_retry_backoff_sec`
(default 5.0) config keys; retried calls reuse the identical prompt file byte-for-byte, no hint of
the prior failure injected.

**Evidence from history — read every iter_0001 sibling's `proposal.md` + `eval/score.json` in full
(`b00a00` 0.882, `b00a01` 0.827, `b01a00` 0.970, `b01a01` screened duplicate `novelty_p=0.04`,
`b02a00` 0.983, `b02a01` 0.984), the baseline (0.209), and this run's three siblings (`b00a00`,
`b01a00`, `b02a00` — all still empty, unmodified attempt dirs, nothing to differentiate against
yet).** All six scored iter_0001 attempts cluster on one layer: Jev decision signals consumed by
the main loop — `observation_signal.py`'s `REPAIRABLE_FAIL_CLASSES` (b00a00), `screen.py`'s
`noul`/`score` confidence gates (b00a01), `judge.py`'s composite weighting (b02a00),
`feedback.py`'s diagnosis gating (b02a01) — plus one grid-sizing mechanism tried twice
(`config.py`/`rollout.py` fallback grid, b01a00/b01a01). None touches `workers.py`/`engines.py`,
the layer that actually spawns the discovery/developer CLI processes. I read
`workers.py::run_worker` (lines 68-96) and `engines.py::HeadlessEngine` (lines 78-124) in full: a
`subprocess.TimeoutExpired` or `FileNotFoundError` returns `{"error": ...}` once, with zero retry,
and `evaluate.py::evaluate_node` (lines 95-99) then permanently records `fail_class="no_artifact"`
for that cell the instant the artifact file is missing — no evaluator is even invoked. This is a
pure infrastructure loss of one full discovery-agent-call budget unit, with no relationship to
whether the agent's *idea* was any good.

**Why this isn't a repeat.** `EXPANSIONS.md` E1 covers a structurally different problem: a
cooperative multi-machine claim/lease protocol (`CLAIM.json`, `lease_sec`, `dreamrsi work`) for
running several concurrent workers against the same run dir, whose reclaim-after-lease-expiry also
lands on `fail_class: "timeout"` — but that is the multi-worker cooperative engine, a large new
subsystem with new state files. This proposal is local to the single existing `headless` engine
already shipped, adds no new files/protocol/claims, and only guards the one `run_worker` call site
against a bare process failure that produced literally nothing. It is also orthogonal to all six
scored siblings: none of them changes how or whether a worker process runs at all — they all
consume signals (`fail_class`, `repairable_p`, `confidence`, grid size) about nodes that already
exist; this prevents a node from being created in a degenerate, information-free state in the
first place, strictly upstream of every one of those mechanisms.

**Expected benefit / risk.** Benefit: reclaims discovery-agent-call budget currently lost outright
to transient CLI/harness flakiness (rate limits, MCP handshake hangs, cold-start slowness near
`worker_timeout_sec`), at the cost of retrying only calls that already produced zero value — never
a completed-but-unproductive agent turn. Also prevents `no_artifact` noise from polluting the
frozen world that `dream.py::evaluate_version` replays every dream cycle (a wasted cell counted in
`Vs = mean_or_none(...)` and in whichever downstream branch-continuation heuristic reads
`fail_class`, including b00a00's own accessor if it lands). Risk: doubles wall time on a genuinely
un-completable task (bounded by a capped, configurable retry count, default 1, and a fail-open
fallback identical to today's `no_artifact` path once retries are exhausted); `worker_retries: 0`
reproduces current behavior exactly.


# improvement.md

## Weakness

A discovery- or developer-agent worker process that fails at the infrastructure level — CLI rate
limit, MCP handshake hang, transient network error, a harness cold-starting past
`worker_timeout_sec` — is never retried, and the resulting empty cell is recorded as a permanent
loss with no relationship to the agent's actual idea quality.

`workers.py::run_worker` (lines 68-96) makes exactly one `subprocess.run(..., timeout=timeout)`
call. On `subprocess.TimeoutExpired` (line 80) or `FileNotFoundError` (line 82) it returns
`{"worker": worker, "error": ...}` once, with no retry logic anywhere in the file.
`engines.py::HeadlessEngine._run`/`discovery`/`developer` (lines 98-124) call it exactly once per
cell and write whatever comes back to `agent_result.json` — again no retry. `evaluate.py::evaluate_node`
(lines 95-99) then checks `os.path.isfile(artifact)`; if the worker never got to write
`task["eval_program"]`, it writes `fail_class="no_artifact"`, `evaluated=False` and **never invokes
the task evaluator at all**. That verdict is permanent: `rollout.py::evaluate_pending` (lines
341-360) builds a `Node` from it and calls `tree.add(node)` exactly once, and per SPEC replay
exactness that observation can never be revisited. The entire discovery-agent-call budget spent on
that cell — the resource the paper explicitly frames the loop's efficiency around — bought nothing:
no proposal, no candidate policy, no signal to the dream phase, only a `no_artifact` tombstone that
subsequent iterations may spend further effort probing (`observation_signal.py`'s
`REPAIRABLE_FAIL_CLASSES` already treats `no_artifact` as worth another attempt at depth+1 — i.e.
the loop already tries to compensate for this class of failure one branch later, at the cost of a
*second* wasted-slot risk, instead of the failed call simply being retried in place).

## Mechanism

Add a bounded, marker-gated retry to `workers.py::run_worker`: new parameters `retries: int = 0`,
`retry_backoff_sec: float = 5.0`, `success_markers: list[str] | None = None`. Wrap the existing
`subprocess.run` call in a loop of up to `retries + 1` attempts. Retry only when **both** hold: (a)
the attempt's result dict contains `"error"` (the process itself failed — timeout or launch
failure, never a completed run, however unproductive); (b) none of `success_markers` exist on disk
yet (so a call that actually wrote something, even moments before a trailing timeout, is never
retried or duplicated). Between attempts, `time.sleep(retry_backoff_sec)`; the identical
`prompt_file` is resent unchanged — no failure text, hint, or guidance is added anywhere. The
returned dict gains `"attempts": k`.

`engines.py::HeadlessEngine.__init__` reads two new config keys, `agent.worker_retries` (default 1)
and `agent.worker_retry_backoff_sec` (default 5.0), from `task["agent"]`. `HeadlessEngine.discovery`
passes `success_markers=[os.path.join(node_dir, "AGENT_DONE"), os.path.join(node_dir, task["eval_program"])]`;
`HeadlessEngine.developer` passes `success_markers=[out]` (the candidate's own output path).

## Expected effect

Discovery quality per agent call: if infra-only failures occur with probability *p* per call
(plausibly low single digits, but nonzero on every multi-hour headless run observed in
`dream-rsi-worker-{codex,dsh,kimi}`), today's permanently-wasted-cell rate is *p*; with one bounded
retry it drops to *p²*, reclaiming ≈(p − p²) of the total call budget as real, evaluated attempts,
at a bounded worst-case cost of one extra subprocess spawn on the *p* fraction that already failed
(never on a successful call). Replay fidelity improves incidentally: fewer `no_artifact` tombstones
enter the frozen world that `dream.py::evaluate_version` replays every dream cycle, so
`Vs = mean_or_none(...)` and any consumer of `fail_class` (including sibling attempts' Jev-signal
mechanisms) see fewer artifact-free nodes that carry no information about policy quality.
Measurable directly by comparing, over N headless-engine iterations with a seeded flaky `custom`
worker, the fraction of cells landing `no_artifact` with `worker_retries=0` vs. `worker_retries=1`.

## Invariants

- **Replay exactness**: unaffected. Retries happen strictly before `tree.add()` in
  `rollout.py::evaluate_pending`; whatever cell ends up recorded is still recorded exactly once.
- **Prefix-only deterministic policies**: unaffected. `stepper`/`replay_world` never see retry
  counts; `plan_grid`/`branch_promising` read only tree state, unchanged.
- **No semantic guidance in the discovery prompt (§5.1)**: explicitly preserved by design — the
  retried call gets the byte-identical `PROMPT.md`, never an edited or failure-annotated variant.
- **Fail-open**: exhausting retries reproduces exactly today's `no_artifact` path; `worker_retries: 0`
  is byte-identical to current behavior.
- **Main-loop semantics**: `rs["agent_calls"]` in `rollout.py` (cell-count based) is left untouched
  deliberately — it still counts one unit per cell, matching every existing budget/report/manifest
  consumer. The only new state is an additive `"attempts"` field in `agent_result.json` for
  observability; nothing existing reads or scores it.

## Implementation sketch

- `workers.py::run_worker` (~68-96): add the three parameters and the retry loop (~20 lines);
  return dict gains `"attempts"`.
- `engines.py::HeadlessEngine.__init__` (~81-96): read `worker_retries`/`worker_retry_backoff_sec`
  (~2 lines).
- `engines.py::HeadlessEngine._run`/`discovery`/`developer` (~98-124): thread the new args and
  build `success_markers` per call site (~10 lines).
- `config.py` `DEFAULTS["agent"]` (line 36-38): add `worker_retries: 1, worker_retry_backoff_sec: 5.0`.
- Optional, purely additive: `rollout.py::evaluate_pending` (~353-358) copies `agent_result.json`'s
  `attempts` into `node.cost["worker_attempts"]` if present.
- Total: ~40-50 new lines, no schema migration (new fields are optional and additive), fully
  backward compatible.

## Acceptance test

A `custom` worker `command_template` pointing to a tiny script that fails (nonzero exit, no
`AGENT_DONE`) on its first invocation (tracked via a counter file in `node_dir`) and succeeds on
its second. Run once with `worker_retries=1`: assert the node ends with `AGENT_DONE` present,
`agent_result.json["attempts"] == 2`, and `eval/score.json.fail_class != "no_artifact"`. Run again
with `worker_retries=0` against the identical script: assert `fail_class == "no_artifact"`,
`attempts == 1` — proving the retry reclaims exactly the call that is wasted today, and that
disabling it exactly reproduces current behavior.

## Risks

A task that genuinely cannot complete within `worker_timeout_sec` doubles its wasted wall time
before giving up — bounded by a small default retry count (1) and full configurability down to 0.
A worker whose `command_template` has non-idempotent side effects on partial runs could misbehave
under retry — mitigated by gating retry strictly on the "produced nothing" marker check, and by
letting operators of unusual custom commands set `worker_retries: 0`. No score comparability risk:
because the first attempt produced no artifact, the retried attempt is filling an empty slot, not
overwriting or averaging with an existing observation.
