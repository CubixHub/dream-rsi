"""Online rollout (paper §3 "Online rollout"; SPEC S2/S8): iteration dirs, grid planning,
the online stepper, node-workspace materialization, evaluation & recording, finalization."""
from __future__ import annotations

import concurrent.futures as cf
import os
import shutil
import string
import subprocess
import sys
import time

from .config import Task
from .evaluate import evaluate_node, artifact_hash
from .policy_runner import run_policy
from .state import now_iso, log_event
from .tree import DiscoveryTree, Grid, Node, atomic_write_json, read_json, cell_id, parse_cell

PROMPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")
SKIP_COPY = {"eval", "PROMPT.md", "proposal.md", "AGENT_DONE", "error.txt", "__pycache__", ".DS_Store"}


class RolloutError(RuntimeError):
    pass


def tree_path(it_dir: str) -> str: return os.path.join(it_dir, "tree.json")
def rstate_path(it_dir: str) -> str: return os.path.join(it_dir, "rollout_state.json")
def pending_path(it_dir: str) -> str: return os.path.join(it_dir, "pending_batch.json")
def manifest_path(it_dir: str) -> str: return os.path.join(it_dir, "live_cycle_manifest.json")
def attempts_dir(it_dir: str) -> str: return os.path.join(it_dir, "attempts")


def baseline_score(task: Task):
    v = read_json(os.path.join(task.baseline_dir(), "eval", "score.json"))
    if not v:
        return None
    if "canonical" in v and v["canonical"] is not None:
        return float(v["canonical"])
    if v.get("score") is not None and "raw_score" in v:      # written by evaluate_node
        return float(v["score"])
    return task.canonical(v.get("score"))


def list_frozen_worlds(task: Task) -> list[str]:
    out = []
    if not os.path.isdir(task.runs_dir()):
        return out
    for name in sorted(os.listdir(task.runs_dir())):
        d = os.path.join(task.runs_dir(), name)
        rs = read_json(rstate_path(d))
        if rs and rs.get("status") == "frozen" and os.path.isfile(tree_path(d)):
            out.append(d)
    return out


def load_manifests(task: Task) -> list[dict]:
    hist = []
    for d in list_frozen_worlds(task):
        m = read_json(manifest_path(d))
        if m:
            hist.append(m)
    return hist


def policy_source(task: Task) -> str:
    with open(task.policy_file(), "r", encoding="utf-8") as f:
        return f.read()


# ---- iteration lifecycle -------------------------------------------------------------
def start_iteration(task: Task, t: int, log=None) -> dict:
    """Create ``runs/iter_t`` with a planned grid. Idempotent."""
    it_dir = task.iteration_dir(t)
    if os.path.isfile(tree_path(it_dir)):
        return read_json(rstate_path(it_dir))
    os.makedirs(attempts_dir(it_dir), exist_ok=True)
    src = policy_source(task)
    ctx = {
        "hard_max_branch_count": int(task["grid"]["hard_max_branch_count"]),
        "hard_max_refine_count": int(task["grid"]["hard_max_refine_count"]),
        "max_workers": task.workers,
        "fallback_branch_count": task.fallback_branch_count,
        "fallback_refine_count": task.fallback_refine_count,
        "history": load_manifests(task),
    }
    out = run_policy({"mode": "plan_grid", "policy_source": src, "context": ctx, "config": task["policy_config"]},
                     task["policy_limits"])
    if out.get("status") == "ok":
        g = out["result"]
        grid = Grid(int(g["branch_count"]), int(g["refine_count"]), str(g.get("reason", "")))
        plan_status = "policy"
    else:
        grid = Grid(task.fallback_branch_count, task.fallback_refine_count,
                    f"fallback: plan_grid failed ({out.get('reason')})")
        plan_status = "fallback"
    tree = DiscoveryTree(t, grid, [], meta={"policy_version": _policy_version_label(task),
                                            "created_at": now_iso(), "plan_status": plan_status})
    tree.save(tree_path(it_dir))
    rs = {"status": "running", "iteration": t, "executed_batches": [], "rounds": 0, "agent_calls": 0,
          "started_at": now_iso(), "finished_at": None, "stop_reason": None, "plan_status": plan_status,
          "policy_sha": _sha(src)}
    atomic_write_json(rstate_path(it_dir), rs)
    if log:
        log("iteration_started", iteration=t, grid=grid.to_dict(), plan_status=plan_status)
    return rs


def _policy_version_label(task: Task) -> str:
    meta = read_json(os.path.join(task.policies_dir(), "current.json")) or {}
    return meta.get("label", "baseline")


def _sha(s: str) -> str:
    import hashlib
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]


def stepper(task: Task, t: int) -> dict:
    """Run the policy as an online stepper against the partial tree. Returns the runner payload."""
    it_dir = task.iteration_dir(t)
    tree = DiscoveryTree.load(tree_path(it_dir))
    rs = read_json(rstate_path(it_dir))
    req = {"mode": "online", "policy_source": policy_source(task), "tree": tree.to_dict(),
           "workers": task.workers, "round_limit": task.k1, "baseline_score": baseline_score(task),
           "executed_batches": rs["executed_batches"], "config": task["policy_config"],
           "directions": task["directions"], "budget": None}
    return run_policy(req, task["policy_limits"])


def materialize_batch(task: Task, t: int, batch: list[str], round_index: int) -> dict:
    """Create node workspaces + PROMPT.md for ``batch``; write pending_batch.json. Idempotent."""
    it_dir = task.iteration_dir(t)
    existing = read_json(pending_path(it_dir))
    if existing and existing.get("cells") == list(batch):
        return existing
    tree = DiscoveryTree.load(tree_path(it_dir))
    from . import workers as W
    # Mixed worker pool (1.5.0): only the headless engine can actually run a different CLI per cell —
    # in-session engines (subagents/teammates/workflow) are always "claude" (the session itself), so
    # the pool is only expanded when it could be acted on. Computed here (once, deterministically by
    # position in the batch) so recall, the headless engine, and the recorded Node.harness all agree.
    agent_cfg = task["agent"]
    if agent_cfg.get("engine") == "headless":
        from .state import log_event
        warn = lambda msg: log_event(task.log_file(), "memory_warning", message=msg)  # noqa: E731
        expanded = W.expand_pool(W.parse_worker_pool(agent_cfg.get("worker", "claude"), warn=warn))
    else:
        expanded = ["claude"]
    cells = []
    for idx, cid in enumerate(batch):
        b, a = parse_cell(cid)
        node_dir = os.path.join(attempts_dir(it_dir), cid)
        parent_dir = task.baseline_dir() if a == 0 else os.path.join(attempts_dir(it_dir), cell_id(b, a - 1))
        if not os.path.isdir(node_dir):
            os.makedirs(node_dir, exist_ok=True)
            _copy_workspace(parent_dir, node_dir)
        harness = W.pick_worker(expanded, idx)
        harness_model = W.resolve_model(agent_cfg, harness, "discovery")
        prompt = render_exploration_prompt(task, t, round_index + 1, cid, node_dir, parent_dir, tree, harness=harness)
        with open(os.path.join(node_dir, "PROMPT.md"), "w", encoding="utf-8") as f:
            f.write(prompt)
        cells.append({"cell": cid, "branch": b, "attempt": a, "node_dir": node_dir, "parent_dir": parent_dir,
                      "prompt_file": os.path.join(node_dir, "PROMPT.md"), "harness": harness,
                      "harness_model": harness_model,
                      "initial_hash": artifact_hash(os.path.join(node_dir, task["eval_program"]))})
    pending = {"iteration": t, "round": round_index + 1, "cells": list(batch), "detail": cells,
               "created_at": now_iso()}
    atomic_write_json(pending_path(it_dir), pending)
    return pending


def _copy_workspace(src_dir: str, dst_dir: str) -> None:
    if not os.path.isdir(src_dir):
        return
    for name in os.listdir(src_dir):
        if name in SKIP_COPY:
            continue
        s, d = os.path.join(src_dir, name), os.path.join(dst_dir, name)
        if os.path.isdir(s):
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)


def render_exploration_prompt(task: Task, t: int, round_no: int, cid: str, node_dir: str, parent_dir: str,
                              tree: DiscoveryTree, harness: str = "claude") -> str:
    with open(os.path.join(PROMPTS_DIR, "exploration.md"), "r", encoding="utf-8") as f:
        tmpl = string.Template(f.read())
    b, a = parse_cell(cid)
    guidance = ""
    dirs = task["directions"]
    if a == 0 and b < len(dirs) and dirs[b]:
        guidance = f"Direction assigned to this branch: {dirs[b]}"
    hist = [task.iteration_dir(i) for i in range(1, t)] + [os.path.abspath(p) for p in task["history_dirs"]]
    history_dir = ", ".join(f"`{h}/attempts/`" if h.startswith(task.runs_dir()) else f"`{h}`" for h in hist) or "(no earlier iterations)"
    from . import memory as M
    from .state import log_event
    recall = M.render_recall_section(task, M.build_recall_query(task, guidance), harness=harness,
                                     warn=lambda msg: log_event(task.log_file(), "memory_warning", message=msg))
    return tmpl.safe_substitute(
        direction_guidance=guidance, node_dir=node_dir, attempts_dir=attempts_dir(task.iteration_dir(t)),
        history_dir=history_dir, baseline_dir=task.baseline_dir(), eval_program=task["eval_program"],
        problem_file=task.path(task["problem_file"]), parent_dir=parent_dir, cell_id=cid, branch=b,
        attempt=a, iteration=t, round=round_no, memory_recall=recall,
    )


def pending_status(task: Task, t: int) -> dict | None:
    it_dir = task.iteration_dir(t)
    p = read_json(pending_path(it_dir))
    if not p:
        return None
    missing = []
    for c in p["detail"]:
        done = os.path.isfile(os.path.join(c["node_dir"], "AGENT_DONE"))
        art_path = os.path.join(c["node_dir"], task["eval_program"])
        # the parent's artifact is copied in at materialization; only a *changed* artifact counts as work
        changed = os.path.isfile(art_path) and artifact_hash(art_path) != c.get("initial_hash")
        c["agent_done"] = done
        c["has_artifact"] = changed
        if not (done or changed):
            missing.append(c["cell"])
    p["missing"] = missing
    return p


# ---- evaluation: parallel, idempotent, optionally detached -----------------------------------------
def eval_progress_path(it_dir: str) -> str: return os.path.join(it_dir, "eval_progress.json")
def eval_lock_path(it_dir: str) -> str: return os.path.join(it_dir, "evaluating.lock")


def _score_file_current(task: Task, node_dir: str) -> dict | None:
    """The cell's eval/score.json if it exists and was computed for the current artifact."""
    v = read_json(os.path.join(node_dir, "eval", "score.json"))
    if not v or "raw_score" not in v:
        return None
    art = os.path.join(node_dir, task["eval_program"])
    h = artifact_hash(art)
    if v.get("artifact_hash") is not None and v["artifact_hash"] != h:
        return None
    if v.get("artifact_hash") is None and h is not None and v.get("fail_class") == "no_artifact":
        return None
    return v


def cells_needing_evaluation(task: Task, t: int, cells: list[str] | None = None) -> list[dict]:
    p = read_json(pending_path(task.iteration_dir(t)))
    if not p:
        return []
    out = []
    for c in p["detail"]:
        if cells and c["cell"] not in cells:
            continue
        if _score_file_current(task, c["node_dir"]) is None:
            out.append(c)
    return out


def evaluate_cells(task: Task, t: int, cells: list[str] | None = None, parallelism: int | None = None,
                   log=None) -> dict:
    """Evaluate pending cells that lack a current score, ``parallelism`` at a time. Idempotent.

    Writes ``eval_progress.json`` so callers can show progress while a slow evaluator runs.
    """
    it_dir = task.iteration_dir(t)
    p = read_json(pending_path(it_dir))
    if not p:
        return {"total": 0, "done": 0, "evaluated": []}
    todo = cells_needing_evaluation(task, t, cells)
    from . import ext
    order_fn = ext.single(task, "cell_order")
    if order_fn and todo:
        try:
            todo = list(order_fn(task, todo))
        except Exception as e:  # noqa: BLE001
            ext._warn(task, f"cell_order hook failed: {e}")
    total = len(p["detail"])
    n = max(1, int(parallelism or task.data.get("eval_parallelism") or task.workers))
    prog = {"iteration": t, "round": p["round"], "total": total, "done": total - len(todo), "todo": [c["cell"] for c in todo],
            "in_progress": [], "started_at": now_iso(), "updated_at": now_iso(), "pid": os.getpid()}
    atomic_write_json(eval_progress_path(it_dir), prog)
    evaluated = []

    def one(c):
        prog["in_progress"].append(c["cell"]); atomic_write_json(eval_progress_path(it_dir), {**prog, "updated_at": now_iso()})
        v = evaluate_node(task, c["node_dir"])
        # stamp the artifact hash so a re-run knows this verdict is current
        sf = os.path.join(c["node_dir"], "eval", "score.json")
        rec = read_json(sf) or {}
        rec["artifact_hash"] = artifact_hash(os.path.join(c["node_dir"], task["eval_program"]))
        atomic_write_json(sf, rec)
        return c["cell"], v

    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        for cid, v in ex.map(one, todo):
            evaluated.append({"cell": cid, "score": v["canonical"], "fail_class": v["fail_class"], "elapsed_sec": v["elapsed_sec"]})
            prog["done"] += 1
            prog["in_progress"] = [x for x in prog["in_progress"] if x != cid]
            prog["todo"] = [x for x in prog["todo"] if x != cid]
            atomic_write_json(eval_progress_path(it_dir), {**prog, "updated_at": now_iso()})
            if log:
                log("cell_evaluated", iteration=t, cell=cid, score=v["canonical"], fail_class=v["fail_class"])
    return {"total": total, "done": prog["done"], "evaluated": evaluated}


def evaluation_status(task: Task, t: int) -> dict:
    """Is a detached evaluator running for this iteration's pending batch, and how far is it?"""
    it_dir = task.iteration_dir(t)
    lock = read_json(eval_lock_path(it_dir))
    prog = read_json(eval_progress_path(it_dir)) or {}
    p = read_json(pending_path(it_dir))
    total = len(p["detail"]) if p else 0
    remaining = len(cells_needing_evaluation(task, t)) if p else 0
    running = False
    if lock:
        pid = lock.get("pid")
        try:
            os.kill(int(pid), 0)
            running = True
        except (OSError, TypeError, ValueError):
            running = False
        if not running:
            try:
                os.unlink(eval_lock_path(it_dir))
            except OSError:
                pass
    return {"running": running, "pid": (lock or {}).get("pid"), "total": total, "done": total - remaining,
            "remaining": remaining, "in_progress": prog.get("in_progress", []) if running else [],
            "started_at": (lock or {}).get("started_at"), "log": os.path.join(it_dir, "eval_worker.log")}


def start_background_evaluation(task: Task, t: int) -> dict:
    """Spawn a detached ``dreamrsi evaluate --pending`` for this iteration; returns its status."""
    it_dir = task.iteration_dir(t)
    st = evaluation_status(task, t)
    if st["running"] or st["remaining"] == 0:
        return st
    logf = open(os.path.join(it_dir, "eval_worker.log"), "a", encoding="utf-8")
    cmd = [sys.executable, "-m", "dream_rsi", "--root", task.root, "evaluate", "--pending", "--iteration", str(t), "--worker-mode"]
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__))) +
           (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True, env=env,
                            cwd=task.project_dir)
    atomic_write_json(eval_lock_path(it_dir), {"pid": proc.pid, "started_at": now_iso(), "iteration": t})
    time.sleep(0.2)
    return evaluation_status(task, t)


def evaluate_pending(task: Task, t: int, log=None, parallelism: int | None = None) -> dict:
    """Evaluate what still needs it (parallel), then record every cell's node and advance the round."""
    it_dir = task.iteration_dir(t)
    p = read_json(pending_path(it_dir))
    if not p:
        raise RolloutError("no pending batch")
    evaluate_cells(task, t, None, parallelism, log)
    tree = DiscoveryTree.load(tree_path(it_dir))
    rs = read_json(rstate_path(it_dir))
    round_no = int(p["round"])
    results = []
    for c in p["detail"]:
        cid = c["cell"]
        if cid in tree:
            continue
        node_dir = c["node_dir"]
        parent = tree.get(cell_id(c["branch"], c["attempt"] - 1)) if c["attempt"] > 0 else None
        v = _score_file_current(task, node_dir)
        if v is None:   # should not happen after evaluate_cells; evaluate inline as a fallback
            v = evaluate_node(task, node_dir)
            v = {**v, "score": v["canonical"]}
        v = {**v, "canonical": v.get("score")}
        node = Node(id=cid, branch=c["branch"], attempt=c["attempt"], parent_id=parent.id if parent else None,
                    seq=tree.next_seq(), round=round_no, created_at=now_iso(), score=v["canonical"],
                    raw_score=v["raw_score"], valid=bool(v["valid"]), evaluated=bool(v["evaluated"]),
                    fail_class=v["fail_class"], error=v["error"], metrics=v["metrics"], tags=list(v.get("tags") or []),
                    artifact_hash=artifact_hash(os.path.join(node_dir, task["eval_program"])),
                    agent_calls=1, cost={"eval_sec": v.get("elapsed_sec")},
                    harness=c.get("harness", "claude"), harness_model=c.get("harness_model"))
        tree.add(node)
        results.append({"cell": cid, "score": node.score, "fail_class": node.fail_class, "harness": node.harness})
    tree.save(tree_path(it_dir))
    rs["executed_batches"].append(list(p["cells"]))
    rs["rounds"] = len(rs["executed_batches"])
    rs["agent_calls"] = int(rs.get("agent_calls", 0)) + len(p["cells"])
    atomic_write_json(rstate_path(it_dir), rs)
    os.unlink(pending_path(it_dir))
    for f in (eval_progress_path(it_dir), eval_lock_path(it_dir)):
        try:
            os.unlink(f)
        except OSError:
            pass
    if log:
        log("round_recorded", iteration=t, round=round_no, results=results, best=tree.best())
    return {"round": round_no, "results": results, "best": tree.best(), "agent_calls": rs["agent_calls"]}


def finalize_iteration(task: Task, t: int, stop_reason: str, log=None) -> dict:
    it_dir = task.iteration_dir(t)
    tree = DiscoveryTree.load(tree_path(it_dir))
    rs = read_json(rstate_path(it_dir))
    if rs.get("status") == "frozen":
        return read_json(manifest_path(it_dir))
    opened = tree.branches()
    depths = [tree.depth(b) for b in opened]
    manifest = {
        "iteration": t, "policy_version": tree.meta.get("policy_version"), "policy_sha": rs.get("policy_sha"),
        "beta": _policy_default_beta(task), "planned_grid": tree.grid.to_dict(),
        "effective_grid": {"branch_count": len(opened), "refine_count": (max(depths) - 1) if depths else 0},
        "opened_branches": len(opened), "max_depth": max(depths) if depths else 0,
        "probes": len(tree), "rounds": rs["rounds"], "best_score": tree.best(),
        "baseline_score": baseline_score(task), "agent_calls": rs["agent_calls"],
        "wall_sec": _elapsed(rs.get("started_at")), "stop_reason": stop_reason, "finished_at": now_iso(),
    }
    atomic_write_json(manifest_path(it_dir), manifest)
    rs.update(status="frozen", finished_at=now_iso(), stop_reason=stop_reason)
    atomic_write_json(rstate_path(it_dir), rs)
    # promote the best artifact of the run to a stable location
    bn = tree.best_node()
    if bn is not None:
        best_dir = os.path.join(it_dir, "best")
        os.makedirs(best_dir, exist_ok=True)
        _copy_workspace(os.path.join(attempts_dir(it_dir), bn.id), best_dir)
        atomic_write_json(os.path.join(best_dir, "best.json"), {"cell": bn.id, "score": bn.score, "raw_score": bn.raw_score})
    if log:
        log("iteration_frozen", iteration=t, manifest=manifest)
    return manifest


def _policy_default_beta(task: Task):
    cfg = task["policy_config"]
    if "beta" in cfg:
        return cfg["beta"]
    import re
    m = re.search(r'config\.get\(\s*[\'"]beta[\'"]\s*,\s*([0-9.]+)', policy_source(task))
    return float(m.group(1)) if m else None


def _elapsed(started_iso: str | None) -> float | None:
    if not started_iso:
        return None
    try:
        from datetime import datetime, timezone
        dt = datetime.strptime(started_iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return round((datetime.now(timezone.utc) - dt).total_seconds(), 1)
    except ValueError:
        return None
