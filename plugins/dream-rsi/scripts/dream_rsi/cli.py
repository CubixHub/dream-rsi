"""``dreamrsi`` CLI (SPEC S11) and the ``step`` state machine (SPEC S9, DESIGN D1)."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

from . import __version__
from .config import Task, ConfigError, find_run_dir, RUN_DIRNAME, DEFAULTS
from .state import State, log_event, now_iso, RunLock, LockHeld
from .tree import atomic_write_json, read_json, DiscoveryTree
from . import rollout as R
from . import dream as D
from .report import brief, report_markdown

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEMPLATES = os.path.join(PLUGIN_ROOT, "templates")
EXAMPLES = os.path.join(PLUGIN_ROOT, "examples")


class CliError(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


def _task(args) -> Task:
    root = args.root or find_run_dir()
    if not root:
        raise CliError(f"no {RUN_DIRNAME}/task.json found (run `dreamrsi init` or pass --root)")
    return Task.load(root)


def _logger(task: Task):
    from .honcho import HonchoLogger, MILESTONES
    from .memory_record import MemoryContext
    hl = HonchoLogger(task["name"], task.data.get("memory", {}).get("honcho"), task.project_dir)
    mem = MemoryContext(task)

    def log(event, **f):
        log_event(task.log_file(), event, **f)
        if event in MILESTONES:
            hl.event(event, **f)
        mem.on_event(event, **f)
    return log


# ------------------------------------------------------------------ step state machine
def compute_step(task: Task, st: State, dry: bool, force: bool, async_eval: bool = False) -> dict:
    """Advance deterministic work (unless dry) and return the next LLM action.

    ``async_eval``: never block on a slow evaluator — start it detached and return ``evaluating``.
    Non-dry steps hold the run lock; a concurrent step returns ``busy`` instead of racing.
    """
    if dry:
        return _compute_step(task, st, True, force, async_eval)
    lock = RunLock(task.path("LOCK"), owner="step", ttl_sec=max(3600.0, float(task["eval_timeout_sec"]) * 4))
    try:
        lock.acquire()
    except LockHeld as e:
        return {"action": "busy", "owner": e.owner, "retry_after_sec": 5,
                "message": "another dreamrsi step is advancing this run; wait a few seconds and call step again"}
    try:
        return _compute_step(task, st, False, force, async_eval)
    finally:
        lock.release()


def _compute_step(task: Task, st: State, dry: bool, force: bool, async_eval: bool) -> dict:
    log = _logger(task)
    if st["phase"] == "idle":
        st.set(phase="explore", substep="round")
    if st["phase"] == "done":
        return {"action": "done", "message": "run complete", "report": report_markdown(task, st)}
    done_logged = st.get("done_logged", False)

    for _ in range(64):     # bounded: each loop advances or returns
        t = int(st["iteration"])
        if st["phase"] == "explore":
            it_dir = task.iteration_dir(t)
            rs = read_json(R.rstate_path(it_dir))
            if rs is None:
                if dry:
                    return {"action": "spawn_discovery", "pending": False, "iteration": t,
                            "message": "iteration not started yet; run `dreamrsi step` (non-dry) to plan the grid"}
                rs = R.start_iteration(task, t, log)
            if rs.get("status") == "frozen":
                st.set(phase="dream", substep="dream_eval")
                continue
            p = R.pending_status(task, t)
            if p:
                if p["missing"] and not force:
                    return _spawn_discovery(task, st, t, p, waiting=True)
                es = R.evaluation_status(task, t)
                if es["running"]:
                    return _evaluating(task, t, es)
                if dry:
                    if es["remaining"] > 0:
                        return _evaluating(task, t, es, will_start=True)
                    return _spawn_discovery(task, st, t, p, waiting=False, dry=True)
                if async_eval and es["remaining"] > 0:
                    es = R.start_background_evaluation(task, t)
                    st.set(substep="evaluating")
                    log("evaluation_started", iteration=t, total=es["total"], remaining=es["remaining"], pid=es["pid"])
                    return _evaluating(task, t, es)
                out = R.evaluate_pending(task, t, log)
                st.bump("agent_calls", len(p["cells"]))
                st.set(substep="round")
                log("round_evaluated", iteration=t, **{k: v for k, v in out.items() if k != "results"})
            if dry:
                # do not run the stepper in dry mode if nothing pending: it would also be side-effect free,
                # but keep hooks fast; describe what will happen instead.
                pass
            payload = R.stepper(task, t)
            status = payload.get("status")
            if status == "need_execution":
                if dry:
                    return {"action": "spawn_discovery", "iteration": t, "round": payload["round"] + 1,
                            "batch": payload["batch"], "materialized": False,
                            "message": "next batch (dry): run `dreamrsi step` to materialize workspaces"}
                pend = R.materialize_batch(task, t, payload["batch"], payload["round"])
                st.set(substep="await_agents")
                log("batch_issued", iteration=t, round=pend["round"], cells=pend["cells"])
                return _spawn_discovery(task, st, t, R.pending_status(task, t), waiting=False)
            if status == "ok":
                reason = payload.get("result", {}).get("stop_reason") or "empty_batch"
                if dry:
                    return {"action": "finalize", "iteration": t, "message": f"rollout will finalize ({reason})"}
                R.finalize_iteration(task, t, reason, log)
                st.set(phase="dream", substep="dream_eval")
                continue
            # policy failed online (disqualified/error): freeze what exists and fall back to baseline policy
            reason = f"deployed policy failed online: {payload.get('reason')}"
            log("policy_failed_online", iteration=t, reason=reason)
            if dry:
                return {"action": "finalize", "iteration": t, "message": reason}
            tree = DiscoveryTree.load(R.tree_path(it_dir))
            _fallback_policy(task, reason)
            if len(tree) == 0:
                # nothing recorded: restart the iteration with the fallback policy
                shutil.rmtree(it_dir, ignore_errors=True)
                st.set(last_error=reason)
                continue
            R.finalize_iteration(task, t, "policy_failed", log)
            st.set(phase="dream", substep="dream_eval", last_error=reason)
            continue

        if st["phase"] == "dream":
            ds = read_json(D.dream_state_path(task, t))
            if ds is None:
                if dry:
                    return {"action": "dream", "iteration": t, "message": "offline phase will start (replay incumbent)"}
                ds = D.start_dream(task, t, st.bump, log)
                st.save()
            if ds.get("status") == "selected":
                _advance_after_select(task, st, t)
                continue
            done_versions = [v["m"] for v in ds["versions"]]
            m_next = max(done_versions) + 1
            if ds.get("awaiting") is not None:
                m = int(ds["awaiting"])
                files = [p for p in D.candidate_files(task, t, m) if os.path.isfile(p)]
                if files:
                    if dry:
                        return {"action": "accept", "iteration": t, "version": f"v{m}", "files": files}
                    D.accept_revision(task, t, m, st.bump, log)
                    st.save()
                    continue
                info = D.prepare_revision(task, t, m)
                return _spawn_developer(task, st, t, info)
            if m_next < task.m:
                if dry:
                    return {"action": "spawn_developer", "iteration": t, "version": f"v{m_next}",
                            "message": "developer prompt will be rendered"}
                info = D.prepare_revision(task, t, m_next)
                st.set(substep="await_developer", current_version=f"v{m_next}")
                return _spawn_developer(task, st, t, info)
            if dry:
                return {"action": "select", "iteration": t}
            sel = D.select(task, t, log)
            st.set(substep="select")
            _advance_after_select(task, st, t, sel)
            continue

        if st["phase"] == "done":
            if not done_logged:
                log("run_done", completed_iterations=st["completed_iterations"], cost=st.get("cost"))
                st.set(done_logged=True)
            return {"action": "done", "message": "run complete", "report": report_markdown(task, st)}
    raise CliError("step did not converge (internal)", 2)


def _advance_after_select(task: Task, st: State, t: int, sel=None):
    sel = sel or read_json(os.path.join(task.dream_dir(t), "selection.json"))
    completed = int(st["completed_iterations"]) + 1 if int(st["completed_iterations"]) < t else int(st["completed_iterations"])
    if completed >= int(st["target_iterations"]):
        st.set(completed_iterations=completed, phase="done", substep="done")
    else:
        st.set(completed_iterations=completed, iteration=t + 1, phase="explore", substep="round", current_version=None)


def _evaluating(task: Task, t: int, es: dict, will_start: bool = False) -> dict:
    return {"action": "evaluating", "iteration": t, "running": es["running"], "will_start": will_start,
            "done": es["done"], "total": es["total"], "remaining": es["remaining"], "in_progress": es["in_progress"],
            "pid": es["pid"], "log": es["log"], "retry_after_sec": 30,
            "message": ("A detached evaluator is scoring the finished attempts; call `dreamrsi step` again later "
                        "(poll `dreamrsi status --brief` for progress). Nothing else to do until it finishes."
                        if es["running"] else
                        "Finished attempts still need evaluation; `dreamrsi step` will evaluate them (add --async to "
                        "detach a background evaluator and return immediately).")}


def _fallback_policy(task: Task, reason: str):
    hist = os.path.join(task.policies_dir(), "history")
    os.makedirs(hist, exist_ok=True)
    shutil.copy2(task.policy_file(), os.path.join(hist, f"failed_{now_iso().replace(':', '')}.py"))
    shutil.copy2(os.path.join(TEMPLATES, "policy_baseline.py"), task.policy_file())
    atomic_write_json(os.path.join(task.policies_dir(), "current.json"),
                      {"label": "baseline(fallback)", "reason": reason, "selected_at": now_iso()})


def _spawn_discovery(task: Task, st: State, t: int, p: dict, waiting: bool, dry: bool = False) -> dict:
    agent = task["agent"]
    cells = []
    for c in p["detail"]:
        cells.append({"cell": c["cell"], "branch": c["branch"], "attempt": c["attempt"], "node_dir": c["node_dir"],
                      "prompt_file": c["prompt_file"], "agent_done": c.get("agent_done", False),
                      "has_artifact": c.get("has_artifact", False), "harness": c.get("harness", "claude"),
                      "harness_model": c.get("harness_model")})
    todo = [c for c in cells if not (c["agent_done"] or c["has_artifact"])] if waiting else cells
    msg = ("Some cells have no AGENT_DONE/artifact yet. Spawn (or re-spawn) agents for the listed cells, wait for "
           "them, then run `dreamrsi step` again. Use `dreamrsi step --force` to evaluate as-is (missing artifacts score as failures)."
           if waiting else "Spawn ONE discovery agent per cell — all in a single message, run_in_background=true — "
                           "wait for all of them to finish, then run `dreamrsi step`.")
    return {"action": "spawn_discovery", "iteration": t, "round": p["round"], "workers": task.workers,
            "engine": agent["engine"], "model": agent["model"], "agent_type": "dream-rsi:discovery-agent",
            "max_turns": agent.get("max_turns", 40), "cells": todo, "all_cells": cells, "waiting": waiting,
            "message": msg}


def _spawn_developer(task: Task, st: State, t: int, info: dict) -> dict:
    agent = task["agent"]
    return {"action": "spawn_developer", "iteration": t, "version": info["version"], "prompt_file": info["prompt_file"],
            "output_files": info["output_files"], "model": agent.get("developer_model", agent["model"]),
            "agent_type": "dream-rsi:policy-developer", "worlds": info["worlds"],
            "message": ("Spawn ONE policy-developer agent per output file (all in one message, background). Each must "
                        "write a complete policy module to its output file. Wait, then run `dreamrsi step`.")}


def render_prompt(action: dict) -> str:
    """Human/LLM-facing rendering of a step action (used by the Stop hook)."""
    a = action.get("action")
    if a == "spawn_discovery":
        cells = action.get("cells", [])
        lines = [f"Dream-RSI iteration {action.get('iteration')}, round {action.get('round')}: online exploration. "
                 f"{action.get('message')}"]
        lines.append(f"Spawn {len(cells)} agent(s) with subagent_type=\"{action.get('agent_type')}\", "
                     f"model=\"{action.get('model')}\", run_in_background=true, ALL in one message:")
        for c in cells:
            lines.append(f"  - cell {c['cell']}: prompt = contents of {c['prompt_file']} (workspace {c['node_dir']})")
        if not cells:
            lines = [f"Dream-RSI iteration {action.get('iteration')}: online exploration. Run `dreamrsi step` (non-dry) "
                     f"to plan the grid / materialize the next batch, then spawn one dream-rsi:discovery-agent per listed "
                     f"cell (all in one message, background) and wait for them."]
        lines.append("When every agent has returned, run `dreamrsi step` and follow its next action.")
        return "\n".join(lines)
    if a == "spawn_developer":
        outs = action.get("output_files", [])
        lines = [f"Dream-RSI iteration {action.get('iteration')}: dreaming — revise the exploration policy ({action.get('version')})."]
        for o in outs:
            lines.append(f"Spawn subagent_type=\"{action.get('agent_type')}\", model=\"{action.get('model')}\", run_in_background=true, "
                         f"prompt = contents of {action.get('prompt_file')} ; it must write the module to {o}")
        lines.append("When the agent(s) have returned, run `dreamrsi step` and follow its next action.")
        return "\n".join(lines)
    if a == "evaluating":
        return (f"Dream-RSI iteration {action.get('iteration')}: evaluation in progress ({action.get('done')}/{action.get('total')} "
                f"cells scored, in progress: {action.get('in_progress')}). Wait about {action.get('retry_after_sec', 30)} s "
                f"(e.g. `sleep 30`), then run `dreamrsi step` again. Do not re-spawn agents and do not re-run evaluations yourself.")
    if a == "busy":
        return "Dream-RSI: another `dreamrsi step` is advancing the run right now. Wait 5 s and run `dreamrsi step` again."
    if a == "done":
        return "Dream-RSI run complete. Run `dreamrsi report` and summarize the result for the user."
    return f"Dream-RSI: {a} — {action.get('message', '')}. Run `dreamrsi step` to continue."


# ------------------------------------------------------------------ commands
def cmd_init(args):
    root = os.path.abspath(args.root or os.path.join(os.getcwd(), RUN_DIRNAME))
    if os.path.isfile(os.path.join(root, "task.json")) and not args.force:
        raise CliError(f"{root} already initialized (use --force to overwrite task.json)")
    os.makedirs(os.path.join(root, "policies"), exist_ok=True)
    data = json.loads(json.dumps(DEFAULTS))
    if args.from_example:
        ex = os.path.join(EXAMPLES, args.from_example)
        if not os.path.isdir(ex):
            raise CliError(f"unknown example {args.from_example} (available: {sorted(os.listdir(EXAMPLES))})")
        for name in os.listdir(ex):
            s, d = os.path.join(ex, name), os.path.join(root, name)
            if name == "task.json":
                data.update(read_json(s))
                continue
            if os.path.isdir(s):
                shutil.copytree(s, d, dirs_exist_ok=True)
            else:
                shutil.copy2(s, d)
    else:
        if not os.path.isfile(os.path.join(root, "problem.md")):
            shutil.copy2(os.path.join(TEMPLATES, "problem_template.md"), os.path.join(root, "problem.md"))
        if not os.path.isfile(os.path.join(root, "evaluate.py")):
            shutil.copy2(os.path.join(TEMPLATES, "evaluate_template.py"), os.path.join(root, "evaluate.py"))
        os.makedirs(os.path.join(root, "baseline"), exist_ok=True)
    for k in ("name", "eval_program", "evaluate", "workers", "rounds_k1", "replay_rounds_k2", "revisions_m", "score_direction"):
        v = getattr(args, k.replace("rounds_k1", "rounds").replace("replay_rounds_k2", "replay_rounds").replace("revisions_m", "revisions"), None)
        if v is not None:
            data[k] = v
    if args.engine:
        data["agent"]["engine"] = args.engine
    if args.model:
        data["agent"]["model"] = args.model
    if getattr(args, "worker", None):
        data["agent"]["worker"] = args.worker
    elif os.environ.get("DREAMRSI_DEFAULT_WORKER") and \
            data["agent"].get("worker", DEFAULTS["agent"]["worker"]) == DEFAULTS["agent"]["worker"]:
        # DREAMRSI_DEFAULT_WORKER only steers *new* task.json scaffolding (--worker on the CLI, or an
        # existing task's own agent.worker, always wins); the plugin's built-in default stays "claude".
        data["agent"]["worker"] = os.environ["DREAMRSI_DEFAULT_WORKER"]
    atomic_write_json(os.path.join(root, "task.json"), data)
    pol = os.path.join(root, "policies", "policy.py")
    if not os.path.isfile(pol) or args.force:
        shutil.copy2(os.path.join(TEMPLATES, "policy_baseline.py"), pol)
        atomic_write_json(os.path.join(root, "policies", "current.json"), {"label": "baseline", "selected_at": now_iso()})
    gi = os.path.join(root, ".gitignore")
    if not os.path.isfile(gi):
        with open(gi, "w") as f:
            f.write("loop.local.json\n__pycache__/\n")
    task = Task.load(root)
    # evaluate the baseline once so baseline_score exists
    bdir = task.baseline_dir()
    if os.path.isfile(os.path.join(bdir, task["eval_program"])) and not os.path.isfile(os.path.join(bdir, "eval", "score.json")):
        from .evaluate import evaluate_node
        v = evaluate_node(task, bdir)
        print(f"baseline evaluated: score={v['canonical']} ({v['fail_class']})")
    if not os.path.isfile(task.state_file()):
        State(task.state_file()).save()
    print(json.dumps({"ok": True, "root": root, "task": data["name"], "policy": pol,
                      "next": "edit problem.md / evaluate.py / baseline, then `dreamrsi step` or /dream-rsi:run"}, indent=2))


def cmd_step(args):
    task = _task(args)
    st = State(task.state_file())
    if args.target is not None:
        st.set(target_iterations=int(args.target))
    try:
        async_eval = bool(getattr(args, "async_eval", False)) or os.environ.get("DREAMRSI_ASYNC_EVAL") == "1"
        action = compute_step(task, st, dry=args.dry, force=args.force, async_eval=async_eval)
    except Exception as e:  # noqa: BLE001
        st.set(last_error=f"{type(e).__name__}: {e}")
        raise
    if args.format == "prompt":
        print(render_prompt(action))
    else:
        print(json.dumps(action, indent=2, default=str))


def cmd_evaluate(args):
    task = _task(args)
    st = State(task.state_file())
    t = int(args.iteration or st["iteration"])
    if args.detach:
        es = R.start_background_evaluation(task, t)
        print(json.dumps(es, indent=2))
        return
    it_dir = task.iteration_dir(t)
    if args.worker_mode:
        R.atomic_write_json(R.eval_lock_path(it_dir), {"pid": os.getpid(), "started_at": now_iso(), "iteration": t})
    try:
        out = R.evaluate_cells(task, t, args.cells or None, args.parallelism, _logger(task))
    finally:
        if args.worker_mode:
            try:
                os.unlink(R.eval_lock_path(it_dir))
            except OSError:
                pass
    print(json.dumps(out, indent=2, default=str))


def cmd_status(args):
    task = _task(args)
    st = State(task.state_file())
    if args.brief:
        print(brief(task, st))
    else:
        print(json.dumps({"state": st.data, "brief": brief(task, st),
                          "worlds": [os.path.basename(w) for w in R.list_frozen_worlds(task)]}, indent=2))


def cmd_report(args):
    task = _task(args)
    print(report_markdown(task, State(task.state_file())))


def cmd_memory(args):
    task = _task(args)
    from . import memory as M
    if args.memory_cmd == "check":
        print(json.dumps(M.check(task), indent=2, default=str))
    elif args.memory_cmd == "recall":
        print(M.recall_preview(task, args.query))
    elif args.memory_cmd == "ingest":
        from . import memory_cognee as MC
        ccfg = MC.CogneeConfig.load(task)
        res = MC.start_detached_ingest(task, ccfg, scope="end_of_run",
                                       warn=lambda m: log_event(task.log_file(), "memory_warning", message=m),
                                       dry_run=bool(args.dry_run))
        print(json.dumps(res, indent=2, default=str))


def cmd_loop(args):
    task = _task(args)
    if args.loop_cmd == "start":
        st = State(task.state_file())
        st.set(target_iterations=int(args.iterations))
        if st["phase"] == "done":
            st.set(phase="explore", substep="round", iteration=int(st["completed_iterations"]) + 1)
        atomic_write_json(task.loop_file(), {"session_id": args.session_id or "", "target_iterations": int(args.iterations),
                                             "started_at": now_iso()})
        print(json.dumps({"ok": True, "loop": task.loop_file(), "target_iterations": int(args.iterations)}))
    elif args.loop_cmd == "stop":
        if os.path.isfile(task.loop_file()):
            os.unlink(task.loop_file())
        print(json.dumps({"ok": True, "stopped": True}))
    elif args.loop_cmd == "status":
        print(json.dumps(read_json(task.loop_file()) or {"active": False}))


def cmd_cancel(args):
    task = _task(args)
    if os.path.isfile(task.loop_file()):
        os.unlink(task.loop_file())
    print("Dream-RSI loop marker removed; run state kept on disk. Use `dreamrsi step` to continue manually.")


def cmd_replay(args):
    task = _task(args)
    with open(args.policy, "r", encoding="utf-8") as f:
        src = f.read()
    world = args.world if os.path.isabs(args.world) else os.path.join(task.runs_dir(), os.path.basename(args.world))
    tree = DiscoveryTree.load(R.tree_path(world))
    cfg = dict(task["policy_config"])
    if args.beta is not None:
        cfg["beta"] = float(args.beta)
    from .replay import replay_world
    r = replay_world(src, tree, task.workers, task.k2, R.baseline_score(task), cfg, D.weights(task),
                     task["policy_limits"], task["directions"])
    r.pop("stderr", None)
    print(json.dumps(r, indent=2))


def cmd_run(args):
    """Full loop without a Claude session: mock or headless engine."""
    task = _task(args)
    from .engines import get_engine
    engine = get_engine(args.engine or task["agent"]["engine"], task, model=args.model, worker=getattr(args, "worker", None))
    st = State(task.state_file())
    st.set(target_iterations=int(args.iterations))
    if st["phase"] == "done":
        st.set(phase="explore", substep="round", iteration=int(st["completed_iterations"]) + 1)
    steps = 0
    while steps < args.max_steps:
        steps += 1
        action = compute_step(task, st, dry=False, force=False)
        a = action["action"]
        if not args.quiet:
            print(f"[step {steps}] {a} " + (f"iter={action.get('iteration')} round={action.get('round')} cells={[c['cell'] for c in action.get('cells', [])]}" if a == "spawn_discovery"
                  else f"iter={action.get('iteration')} {action.get('version', '')}"), file=sys.stderr)
        if a == "done":
            print(action["report"])
            return
        if a == "spawn_discovery":
            engine.discovery(action)
        elif a == "spawn_developer":
            engine.developer(action)
        elif a in ("busy", "evaluating"):
            # self-discovered (iter4 b02a00): transient contention with another step or a detached evaluator on
            # the same root is a wait, not a failure (a stale lock is broken by RunLock's own staleness rule).
            wait = float(action.get("retry_after_sec", 5))
            if not args.quiet:
                print(f"[step {steps}] {a}: waiting {wait:g}s", file=sys.stderr)
            time.sleep(wait)
            steps -= 1
        else:
            raise CliError(f"unexpected action {a}", 2)
    raise CliError("max steps exceeded", 2)


def cmd_selftest(args):
    import tempfile
    tmp = tempfile.mkdtemp(prefix="dreamrsi-selftest-")
    root = os.path.join(tmp, RUN_DIRNAME)
    ns = argparse.Namespace(root=root, force=False, from_example="toy-task", name=None, eval_program=None, evaluate=None,
                            workers=3, rounds=3, replay_rounds=None, revisions=2, score_direction=None, engine="mock", model=None, worker=None)
    cmd_init(ns)
    # selftest is a throwaway self-check, not a real run: never let an "auto"-enabled memory layer
    # (reachable local Honcho/LLM Wiki + ambient workspace env vars from whatever project this runs
    # inside) write real session/message/page data on the user's behalf.
    selftest_task = Task.load(root)
    selftest_task.data["memory"]["honcho"]["recall_enabled"] = False
    selftest_task.data["memory"]["honcho"]["record_enabled"] = False
    selftest_task.data["memory"]["llm_wiki"]["enabled"] = False
    selftest_task.data["memory"]["cognee"]["enabled"] = False
    selftest_task.data["memory"]["cognee"]["write"] = "off"
    selftest_task.save()
    ns2 = argparse.Namespace(root=root, engine="mock", model=None, worker=None, iterations=2, max_steps=200, quiet=not args.verbose)
    cmd_run(ns2)
    task = Task.load(root)
    worlds = R.list_frozen_worlds(task)
    sel = read_json(os.path.join(task.dream_dir(2), "selection.json"))
    ok = len(worlds) == 2 and sel is not None and len(sel["versions"]) >= 2
    print(json.dumps({"selftest": "PASS" if ok else "FAIL", "worlds": len(worlds), "selection": sel and sel["note"],
                      "dir": tmp if (args.keep or not ok) else "(removed; use --keep to inspect)"}))
    if ok and not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    if not ok:
        raise CliError("selftest failed", 2)


def build_parser():
    p = argparse.ArgumentParser(prog="dreamrsi", description="Dream-RSI loop runtime for Claude Code")
    p.add_argument("--root", help=f"path to the {RUN_DIRNAME} directory (default: discovered from cwd)")
    p.add_argument("--version", action="version", version=f"dreamrsi {__version__}")
    sp = p.add_subparsers(dest="cmd", required=True)

    a = sp.add_parser("init", help="scaffold a run directory")
    a.add_argument("--name"); a.add_argument("--eval-program", dest="eval_program"); a.add_argument("--evaluate")
    a.add_argument("--workers", type=int); a.add_argument("--rounds", type=int); a.add_argument("--replay-rounds", dest="replay_rounds", type=int)
    a.add_argument("--revisions", type=int); a.add_argument("--score-direction", dest="score_direction", choices=["max", "min"])
    a.add_argument("--engine", choices=["subagents", "teammates", "headless", "mock", "workflow"]); a.add_argument("--model")
    a.add_argument("--worker", help="single name, comma-separated list, or 'name:weight,...' for a mixed pool "
                                    "(e.g. claude,agy or claude:2,agy:1); see agent.worker in task.json")
    a.add_argument("--from-example", dest="from_example"); a.add_argument("--force", action="store_true")
    a.set_defaults(fn=cmd_init)

    s = sp.add_parser("step", help="advance deterministic work and print the next LLM action")
    s.add_argument("--dry", action="store_true", help="do not change state; describe the next action")
    s.add_argument("--force", action="store_true", help="evaluate a pending batch even if agents did not finish")
    s.add_argument("--format", choices=["json", "prompt"], default="json")
    s.add_argument("--target", type=int, help="set target_iterations")
    s.add_argument("--async", dest="async_eval", action="store_true",
                   help="never block on evaluation: detach a background evaluator and return action=evaluating")
    s.set_defaults(fn=cmd_step)

    ev = sp.add_parser("evaluate", help="evaluate finished attempts of the pending batch (parallel, idempotent)")
    ev.add_argument("cells", nargs="*", help="cell ids (default: all pending cells that need it)")
    ev.add_argument("--pending", action="store_true", help="all pending cells needing evaluation")
    ev.add_argument("--iteration", type=int); ev.add_argument("--parallelism", type=int)
    ev.add_argument("--detach", action="store_true", help="run in a detached background process and return")
    ev.add_argument("--worker-mode", dest="worker_mode", action="store_true", help=argparse.SUPPRESS)
    ev.set_defaults(fn=cmd_evaluate)

    st = sp.add_parser("status"); st.add_argument("--brief", action="store_true"); st.set_defaults(fn=cmd_status)
    sp.add_parser("report").set_defaults(fn=cmd_report)
    sp.add_parser("cancel").set_defaults(fn=cmd_cancel)

    mem = sp.add_parser("memory", help="continual-learning memory layer (Honcho + LLM Wiki)")
    msp = mem.add_subparsers(dest="memory_cmd", required=True)
    msp.add_parser("check", help="reachability + resolved workspace/session/wiki project (no secrets)")
    mr = msp.add_parser("recall", help="print what the recall section would inject into a prompt")
    mr.add_argument("query")
    mi = msp.add_parser("ingest", help="manually trigger the end-of-run Cognee ingest (detached)")
    mi.add_argument("--dry-run", action="store_true", help="list materials that would be ingested; no subprocess")
    mem.set_defaults(fn=cmd_memory)

    lp = sp.add_parser("loop"); lsp = lp.add_subparsers(dest="loop_cmd", required=True)
    ls = lsp.add_parser("start"); ls.add_argument("--iterations", type=int, required=True); ls.add_argument("--session-id", dest="session_id")
    lsp.add_parser("stop"); lsp.add_parser("status"); lp.set_defaults(fn=cmd_loop)

    rp = sp.add_parser("replay", help="replay one policy over one world (debug)")
    rp.add_argument("--policy", required=True); rp.add_argument("--world", required=True); rp.add_argument("--beta", type=float)
    rp.set_defaults(fn=cmd_replay)

    rn = sp.add_parser("run", help="run the loop with the mock or headless engine (no Claude session needed)")
    rn.add_argument("--iterations", type=int, default=1); rn.add_argument("--engine", choices=["mock", "headless"])
    rn.add_argument("--model"); rn.add_argument("--worker", help="single name or a mixed pool, e.g. claude,agy or claude:2,agy:1")
    rn.add_argument("--max-steps", dest="max_steps", type=int, default=500)
    rn.add_argument("--quiet", action="store_true"); rn.set_defaults(fn=cmd_run)

    mp = sp.add_parser("mcp", help="run the stdio MCP server exposing the loop as tools")
    mp.set_defaults(fn=lambda a: __import__("dream_rsi.mcp_server", fromlist=["serve"]).serve())

    se = sp.add_parser("selftest"); se.add_argument("--verbose", action="store_true"); se.add_argument("--keep", action="store_true"); se.set_defaults(fn=cmd_selftest)
    return p


def main(argv=None) -> int:
    p = build_parser()
    args = p.parse_args(argv)
    try:
        args.fn(args)
        return 0
    except CliError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.code
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
