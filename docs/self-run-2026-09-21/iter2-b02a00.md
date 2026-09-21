<!-- Dream-RSI self-run 2026-09-21 · iteration 2 · cell b02a00 · judge score 0.980889 · fail_class ok -->

# Proposal

# Proposal (b02a00, iteration 2)

**Mechanism.** Every one of Jev's six feature call sites — `judge.py:58-59`, `enrich.py:41,44`
(`failure_triage`), `feedback.py:39,49` (`diagnosis`, once per replayed world), `screen.py:66,69`
(`_novelty`) and `screen.py:96,100` (`_speculative`), `candidate_screen.py:21,23` — independently
calls `get_client(task, jev_config(task))` (`client.py:149`), which constructs a **fresh**
`JevClient`/`MockJevClient` every time. `JevClient.ask` (`client.py:53`) already increments
`self.calls`/`self.cache_hits` and, on a real network call, already receives a `usage` object from
the API (confirmed live in
`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/jev-cache/*.json`, e.g. `"usage": {"input_tokens":
2023, "output_tokens": 19}`) — but since a new client is built per call, those counters are
discarded the instant the call returns, and `usage` is written only into the per-call cache file,
never read back or aggregated. Nowhere in the run — not `state.json["cost"]`
(`state.py:21`, keys `agent_calls`/`developer_calls`/`replay_cells`/`replay_reveals` only), not
`report.py`'s `## Cost split` (`report.py:48-53`), not `log.jsonl` — is there a single number for
how many real Jev API calls a run made, how much latency they cost, or how many tokens they
consumed. I add `feature: str = "unknown"` to `ask()`'s signature (both client classes), thread
`task` into both constructors, and have `ask()` emit one `log_event(task.log_file(), "jev_call",
feature=..., elapsed_sec=..., cache_hit=..., usage=..., mock=...)` per call, reusing the
already-existing, already-concurrent-safe append-log machinery (`state.py:47-51`,
`config.py:161`) that `cli.py`'s `log()` wrapper already uses for `batch_issued`/`cell_evaluated`.
`report.py` gains a `## Jev cost` section that reads `log.jsonl`, filters `event=="jev_call"`, and
renders per-feature call counts, cache-hit rate, total elapsed seconds, and summed
input/output tokens where present — with zero new dependency from `dream_rsi` on `dream_rsi_jev`
(the base package parses its own neutral event log, it never imports the variant).

**Evidence from history.** I read every `proposal.md` under `runs/iter_0001/attempts/*` (6 files:
`b00a00` 0.882, `b00a01` 0.827, `b01a00` 0.970, `b01a01` — duplicate, screened out
`novelty_p=0.04`, `b02a00` 0.983, `b02a01` 0.984) and the baseline (0.209), all with their
`eval/score.json`. Every one targets *decision logic that consumes* an already-recorded Jev
signal: `observation_signal.py`'s repairability tuple (`b00a00`), confidence-gating `screen.py`'s
`noul`-based skips and a mislabeled `failure.confidence` field (`b00a01`), the cold-start grid in
`config.py`/`rollout.py` (`b01a00`/`b01a01`), `judge.py`'s composite-scoring formula weighting
(`b02a00`), and gating `feedback.py`'s diagnosis call on trajectory length (`b02a01`). None
touches `client.py`, the cost/observability layer, or `report.py`. I also checked
`docs/EXPANSIONS.md` E4 ("Per-worker accounting") and E13 ("Budget and cost controls"): E4
aggregates `agent_result.json` from the **discovery-agent worker** path (Claude/Codex/Kimi CLI
cost) into `.dream-rsi/workers/<worker>.json` — a different subsystem entirely, no mention of
Jev/System One. E13's `budget` dict (`max_agent_calls`, `max_usd`, `max_wall_sec`) is also scoped
to the discovery-agent path and is an *enforcement* gate, not instrumentation of the evaluator.
Neither idea, nor any iteration-1 attempt, gives the evaluator itself a cost ledger. The
`iter_0001` siblings in this run's own `attempts_dir` (`b00a00`, `b01a00`) have no `proposal.md`
or score yet, so there is nothing further to differentiate against there.

**Why it's not a repeat.** This is a fourth structurally distinct area (after: consuming Jev
signals in main-loop decisions; the cold-start grid; the judge's own scoring math): it instruments
the *evaluator's own resource cost* — one of the paper's named objectives ("evaluator fidelity/
latency/cost" per `problem.md`) that currently has zero visibility anywhere in the system, verified
against a live run's cache directory (9 real cached calls in
`dream-rsi-jev-demo/.dream-rsi/jev-cache/`, one with real `usage` tokens) versus `log.jsonl` (11
events, exactly one mentioning `"cost"`, and that one is the main-loop `run_done` dump containing
no Jev fields at all).

**Expected benefit / risk.** Benefit: a developer (or a future self-improvement iteration)
tuning `min_confidence`, `duplicate_threshold`, or `min_p` gates currently has no cost number to
weigh against — this makes that tradeoff visible for the first time, at zero added Jev calls
(pure instrumentation of calls already happening) and negligible overhead (one small JSON line
append, already the pattern used elsewhere in the codebase). Risk: concurrent appends to one file
from multiple threads/processes could interleave if a write exceeds the OS's atomic-append
guarantee (~4KB on POSIX local filesystems); bounded because each `jev_call` record is a few
hundred bytes and the exact same append pattern already carries this same bound today for every
other `log_event` call in the codebase. The `_record` helper is wrapped in `try/except: pass` so a
logging failure can never break an actual evaluator call — fail-open, matching the rest of the
system.


# improvement.md

## Weakness

The Jev variant makes up to six real, billable System One API calls per node
(`judge.py:58-59`; `enrich.py:41,44` failure triage; `feedback.py:39,49` diagnosis, once per
replayed world; `screen.py:66,69` novelty and `screen.py:96,100` speculative screening;
`candidate_screen.py:21,23`), and every call site independently calls `get_client(task,
jev_config(task))` (`client.py:149`), which constructs a **fresh** `JevClient`/`MockJevClient`
each time. `JevClient.ask` (`client.py:53-83`) already increments `self.calls`/`self.cache_hits`
and, on a real call, already receives a `usage` object from the API — confirmed live in
`/Users/danrodd/dream-rsi-jev-demo/.dream-rsi/jev-cache/32ff53a....json`:
`"usage": {"input_tokens": 2023, "output_tokens": 19}`. Because the client is rebuilt per call,
those counters are thrown away the instant `ask()` returns, and `usage` is written only into the
per-call cache file, never read back. That demo run's `jev-cache/` directory holds 9 cached real
calls; its `log.jsonl` (11 events total) mentions `"cost"` exactly once, in the main-loop
`run_done` dump of `state.json["cost"]` (`state.py:21`: `agent_calls`, `developer_calls`,
`replay_cells`, `replay_reveals` — all main-loop, none Jev). `report.py`'s `## Cost split`
(`report.py:48-53`) reads that same dict. Result: one of the paper's named objectives —
"evaluator fidelity/latency/cost" — has literally zero recorded signal for the evaluator in this
system, even though the exact numbers needed (tokens, elapsed time, cache-hit rate) are already
being computed and discarded on every call.

## Mechanism

Add `feature: str = "unknown"` to the signature of `JevClient.ask` and `MockJevClient.ask`
(`client.py:53`, `111`), and `task` to both constructors (also threaded through by
`get_client(task, cfg)`, which already receives `task` at `client.py:149` but currently drops it
for `MockJevClient()`). At the end of every `ask()` call (cache hit, real network success, or
mock), call a new module-level helper `_record(task, feature, elapsed_sec, cache_hit, usage,
model, mock)` that does one thing: `log_event(task.log_file(), "jev_call", feature=feature,
elapsed_sec=round(elapsed_sec, 3), cache_hit=cache_hit, usage=usage, model=model, mock=mock)`,
reusing `log_event` and `Task.log_file()` (`state.py:47-51`, `config.py:161`) — the same
append-only JSONL machinery `cli.py`'s `log()` wrapper already uses for `batch_issued`/
`cell_evaluated`/`run_done`. Update the six call sites to pass their own feature name, e.g.
`client.ask(state, questions, feature="judge")` in `judge.py:59`. `report.py::report_markdown`
gains a `## Jev cost` section: read `task.log_file()` line by line, filter `event=="jev_call"`,
group by `feature`, and render calls, cache-hit rate, total elapsed seconds, and summed
`input_tokens`/`output_tokens` where `usage` is present. `dream_rsi` does not import
`dream_rsi_jev` for this — it only parses its own neutral event log — preserving the existing
one-directional dependency (`dream_rsi_jev` depends on `dream_rsi`, never the reverse).

## Expected effect

This adds no new Jev calls and no change to any judgment, so discovery quality and replay
fidelity are untouched. On evaluator fidelity/latency/cost specifically: it converts an
objective the harness currently cannot report on at all into a visible per-run number. On a run
like the demo (9 real calls, ~2000 input tokens each observed), the new section would show
roughly `judge: 4 calls, ~8k tokens`, `novelty/speculative: ~4 calls`, etc. — the first time any
component of this system can say "the evaluator cost N calls / T seconds / K tokens" instead of
nothing. Measured via the acceptance test below (call count and token sum in the rendered report
must match what was actually sent, exactly, since both are read from the same `usage` object the
API already returns).

## Invariants

- **Replay exactness**: untouched — no change to what gets written into `eval/score.json` or any
  node's recorded observation; `jev_call` events go only to `log.jsonl`, a side channel already
  used for non-authoritative telemetry.
- **Prefix-only deterministic policies**: untouched — policies never see `log.jsonl`.
- **No semantic guidance into the discovery prompt**: untouched — nothing here touches
  `rollout.py`'s prompt rendering or `prompts/exploration.md`.
- **Fail-open**: `_record` is wrapped in `try/except Exception: pass` so a logging failure (disk
  full, permission error) can never abort or alter the actual `ask()` return value or any Jev
  judgment.
- **Main-loop semantics unchanged**: no change to `rollout.py`, `dream.py`, `tree.py`, `state.py`'s
  `bump()`, or any decision threshold; purely additive instrumentation plus a new report section.

## Implementation sketch

- `client.py` (~25 lines changed/added): `feature` param on both `ask()` methods; `task` param on
  both `__init__`s; module-level `_record(...)` helper; `get_client` passes `task=task` to
  `MockJevClient` too (currently dropped).
- `judge.py`, `enrich.py`, `feedback.py`, `screen.py` (×2 call sites), `candidate_screen.py`: one
  keyword argument added per existing `client.ask(...)` call (6 one-line edits).
- `report.py` (~20 lines added): a `_jev_cost(task)` reader/aggregator and a `## Jev cost` section
  in `report_markdown`; degrades to an empty/omitted section if `log.jsonl` has no `jev_call`
  events (e.g. Jev disabled) — no crash.
- Fully backward compatible: `feature` and `task` both default such that omitting them reproduces
  today's behavior exactly (no `task` → `_record` no-ops); no schema migration, no `task.json`
  config keys required (though a `jev.cost_log: true|false` toggle could be added trivially if
  wanted).

## Acceptance test

Run the mock engine (`DREAMRSI_JEV_MOCK=1`) for one iteration with Jev enabled, so every feature
fires at least once (small task, `screening_budget` permissive). Assert: (a) `log.jsonl` contains
at least one `jev_call` event per enabled feature (`judge`, `failure_triage` if any failure
occurred, `novelty`, `speculative`, `diagnosis` if a replay ran, `candidate_screen`); (b)
`dreamrsi report`'s Markdown output contains a `## Jev cost` section whose per-feature call count
equals the count of matching `jev_call` events in `log.jsonl` (exact match, not approximate); (c)
a control run with `jev.enabled: false` produces zero `jev_call` events and the report either
omits the section or shows all-zero counts, never raising. Pass criterion: all three hold and no
existing test in the repo's suite regresses (`ask()`'s return value is provably unchanged since
`_record` is called after the value is already computed, never mutating it).

## Risks

Concurrent writers appending to one `log.jsonl` from multiple threads (`HeadlessEngine.discovery`'s
`ThreadPoolExecutor`, `engines.py:107-113`) could interleave a `jev_call` line if a record exceeds
the OS's atomic-append guarantee (~4KB on POSIX local filesystems); bounded because each record is
a few hundred bytes (feature name, three numbers, a small `usage` dict) and every other
`log_event` call in this codebase already carries the identical exposure without an incident
report in any of the run directories inspected. A worse risk is silently wrong numbers if `usage`
is absent or shaped differently in a future API version; mitigated by aggregating with
`.get(...)` defaults (missing usage just shows as 0 tokens, calls/latency still recorded) rather
than assuming a fixed schema.
