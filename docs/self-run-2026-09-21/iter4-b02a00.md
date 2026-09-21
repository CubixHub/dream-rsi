# iter 4 / b02a00

Judge score: 0.920456 · novelty 0.87 · mechanism orchestration

## Weakness
`cmd_run` (`plugins/dream-rsi/scripts/dream_rsi/cli.py:437-463`) is the full-loop headless runner
used both by the plain `dreamrsi run` CLI command *and*, internally, by `mcp_server.py`'s
`dreamrsi_run_start` tool (`mcp_server.py:150-166`), which spawns `subprocess.run([DREAMRSI] + ra +
["run", ...])` in a background thread against that same code path. Its while-loop drives
`compute_step` (line 449) and recognizes exactly three actions — `"done"`, `"spawn_discovery"`,
`"spawn_developer"` — falling through to `raise CliError(f"unexpected action {a}", 2)` (line 462)
for anything else, which `main()` (lines 544-552) turns into an immediate `sys.exit(2)`. But
`compute_step` can legitimately return two more actions this loop never anticipates:

1. `"busy"` (`cli.py:60`) whenever `RunLock.acquire()` raises `LockHeld` because another
   `dreamrsi step`/`dreamrsi run` process holds the lock on the same root — exactly the
   concurrency `mcp_server.py`'s own surface invites: `dreamrsi_step`, `dreamrsi_run_start`, and a
   Stop-hook-armed `dreamrsi step --dry` loop (`hooks/scripts/stop-hook.sh:20`) can all target the
   same root at once, since `_root_args` (`mcp_server.py:25-33`) resolves every tool to the same
   `find_run_dir`/`task.json`.
2. `"evaluating"` (`cli.py:93-94`, via `_evaluating`), returned unconditionally whenever
   `R.evaluation_status(task, t)["running"]` is true — i.e. whenever *any* process has a detached
   evaluator running on this root, regardless of who started it. `dreamrsi_evaluate`
   (`mcp_server.py:64-67`) exposes `detach: true` for exactly this — an orchestrator scoring
   finished cells "as soon as they finish" while other work continues — which is precisely the
   state a concurrently-running `dreamrsi run` will observe on its next poll.

Neither path is rare or hypothetical: the `es["running"]` check (line 93) runs before any
`dry`/`async_eval` branching, so it fires for cmd_run's plain, non-async
`compute_step(task, st, dry=False, force=False)` call (line 449) exactly like every other caller.
The first time two of the harness's own documented, MCP-exposed entry points touch the same root —
`dreamrsi_run_start` racing `dreamrsi_evaluate(detach=true)`, two concurrent `dreamrsi_run_start`
calls, or a Stop-hook loop racing a background run — the background run silently dies with
`error: unexpected action busy` (or `evaluating`) and exit code 2. `mcp_server.py`'s own job record
(`_JOBS[job]["status"]`, line 164) then just reads `"failed (exit 2)"`, giving the orchestrating
agent no signal that this was transient lock/evaluator contention rather than a real defect in the
run.

## Mechanism
Extend `cmd_run`'s action dispatch (`cli.py:447-463`) with one more branch, placed after
`spawn_developer` and before the final `else: raise CliError`, that waits and retries instead of
crashing:
```python
if a in ("busy", "evaluating"):
    if not args.quiet:
        print(f"[step {steps}] {a}: waiting {action.get('retry_after_sec', 5)}s", file=sys.stderr)
    time.sleep(float(action.get("retry_after_sec", 5)))
    steps -= 1   # a wait cycle spends no step budget
    continue
```
Add `import time` to cli.py's existing stdlib import block (not currently imported there). No
change to `compute_step`, `RunLock`, or `_evaluating` — only to how `cmd_run`'s pre-existing
while-loop consumes their already-emitted `retry_after_sec` field.

## Expected effect
This targets replay-loop reliability and multi-harness cooperation, not discovery quality per
call. Effect is binary per affected run: a background `dreamrsi run` (whether launched from the
CLI or via `dreamrsi_run_start`) that would previously crash outright the instant it observed
transient lock or evaluator contention now waits and completes normally instead. Measure it by
counting `mcp-run-*.log` job failures whose tail is `error: unexpected action busy` or `evaluating`
before vs. after the fix, in a scripted test that deliberately races two `dreamrsi_run_start`
calls (or one `dreamrsi_run_start` plus one `dreamrsi_evaluate(detach=true)`) against the same
root: expected failure rate drops from ~100% (deterministic crash on contention) to 0%, at the
cost of `retry_after_sec` (5–30s) of added wall-clock latency per contention event, no added agent
or Jev calls.

## Invariants
- Replay exactness: untouched — no evaluation or observation-recording code is touched.
- Prefix-only deterministic policies: untouched — no policy code touched.
- No semantic guidance injected into the discovery prompt: untouched — this is orchestration glue,
  not prompt content; it mirrors retry text `cmd_step`'s own `--format prompt` rendering already
  gives interactive agents for the same two actions (`cli.py:273-278`).
- Fail-open: this *is* the fix — today `cmd_run` fails closed (crash, exit 2) on two transient,
  by-design-recoverable states; after the change it fails open (wait, retry), matching the
  behavior `compute_step`'s own docstring promises callers ("another step is running: wait 5 s").
- Main-loop semantics unchanged: no change to `state.json` fields, `compute_step`'s return
  contract, or any decision logic — only to how one internal driver (`cmd_run`) consumes an
  already-existing return value it previously mishandled.

## Implementation sketch
Single file, `cli.py`: add `import time` to the top-of-file stdlib imports (alongside existing
`argparse`/`json`/`os`/`shutil`/`sys`), and the ~6-line branch above inside `cmd_run`'s while-loop.
No new config keys — reuse `retry_after_sec` already emitted by `compute_step` (`busy`: hardcoded
5, `cli.py:60`; `evaluating`: 30, `cli.py:199`). No migration or compat notes: the prior behavior
(hard crash) was never a documented contract, only an unhandled case.

## Acceptance test
Add a test (e.g. in `plugins/dream-rsi/tests/`) using the existing `mock` engine and `toy-task`
example (the same fixtures `cmd_selftest`, `cli.py:466-484`, already uses): scaffold a run dir,
then in-process acquire `task.path("LOCK")` directly (bypassing `RunLock`, simulating a concurrent
holder) before calling `cmd_run` with a small `--max-steps`; monkeypatch `time.sleep` to a no-op so
the test is fast, release the lock after one iteration via a background thread/timer. Assert: (a)
`cmd_run` does not raise `CliError`, (b) it retries at least once (assert `time.sleep` was called
with the `busy` action's `retry_after_sec=5`), (c) once the lock is released the run proceeds to
`phase="done"`. A second variant monkeypatches `R.evaluation_status` to return
`{"running": True, ...}` once then `{"running": False, "remaining": 0, ...}`, asserting the same
wait-then-proceed behavior for `"evaluating"`. Pass criterion: both scenarios exit 0 and reach
`done`, versus today's deterministic exit code 2 with `error: unexpected action busy`/`evaluating`.

## Risks
A permanently stuck lock cannot turn this into an infinite loop: `RunLock`'s own staleness check
(`state.py:85-91`) reclaims the lock once its holder's pid is dead (same host) or its TTL
(`max(3600, eval_timeout_sec*4)`) elapses, so a genuinely stuck lock is eventually broken by the
*next* contending process, not by this loop spinning forever; `--max-steps` (default 500) remains
the outer bound regardless. The one behavior change: a caller that today relies on `dreamrsi run`
exiting non-zero the instant something else touches the root will instead see it wait and
continue — bounded and intentional, since that "something else" is itself a supported, documented
concurrent use of the same root (another step, or a detached evaluator), not a foreign process.
