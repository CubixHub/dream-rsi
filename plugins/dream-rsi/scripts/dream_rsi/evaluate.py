"""Run the task evaluator on one node workspace and normalize its verdict (SPEC S3/S4)."""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import time

from .config import Task
from .tree import FAIL_CLASSES, read_json, atomic_write_json


def artifact_hash(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return "sha256:" + hashlib.sha256(f.read()).hexdigest()[:16]
    except OSError:
        return None


def _normalize(verdict: dict | None, exit_code: int | None, stderr: str, timed_out: bool) -> dict:
    out = {"score": None, "valid": False, "evaluated": False, "fail_class": "runtime", "error": None, "metrics": {}}
    if timed_out:
        out.update(fail_class="timeout", error="evaluator timed out", evaluated=True)
        return out
    if not isinstance(verdict, dict):
        out.update(error=f"evaluator produced no verdict (exit {exit_code}): {stderr[-600:]}", evaluated=True)
        return out
    raw = verdict.get("score")
    try:
        raw = None if raw is None else float(raw)
        if raw is not None and (raw != raw or raw in (float("inf"), float("-inf"))):
            raw = None
    except (TypeError, ValueError):
        raw = None
    fc = str(verdict.get("fail_class") or ("ok" if raw is not None else "invalid"))
    if fc not in FAIL_CLASSES:
        fc = "invalid"
    out.update(
        score=raw,
        valid=bool(verdict.get("valid", raw is not None)),
        evaluated=True,
        fail_class=fc if raw is None or fc != "ok" else "ok",
        error=(str(verdict["error"])[:2000] if verdict.get("error") else None),
        metrics=dict(verdict.get("metrics") or {}),
    )
    if raw is None and out["fail_class"] == "ok":
        out["fail_class"] = "invalid"
    return out


def _enrich(task: Task, node_dir: str, verdict: dict, ctx: dict) -> dict:
    from . import ext
    verdict.setdefault("metrics", {})
    verdict.setdefault("tags", [])
    for spec, res, err in ext.call(task, "enrichers", node_dir, dict(verdict), ctx):
        if err:
            verdict["metrics"].setdefault("_enricher_errors", []).append({spec: err})
            continue
        if isinstance(res, dict):
            for k, v in (res.get("metrics") or {}).items():
                verdict["metrics"][k] = v
            for t in res.get("tags") or []:
                if t not in verdict["tags"]:
                    verdict["tags"].append(t)
            if res.get("fail_class") in FAIL_CLASSES:
                verdict["fail_class"] = res["fail_class"]
    return verdict


def evaluate_node(task: Task, node_dir: str) -> dict:
    """Returns the normalized verdict and writes ``eval/score.json`` + ``eval/stdout.txt``.

    Extension points (ext.py): ``screeners`` may return a verdict that replaces the evaluator run
    (e.g. a duplicate or a screened-out attempt); ``enrichers`` may add ``metrics``/``tags`` afterwards.
    """
    from . import ext
    eval_dir = os.path.join(node_dir, "eval")
    os.makedirs(eval_dir, exist_ok=True)
    artifact = os.path.join(node_dir, task["eval_program"])
    started = time.time()
    ctx = {"artifact": artifact, "eval_dir": eval_dir}
    if os.path.isfile(artifact):
        for spec, res, err in ext.call(task, "screeners", node_dir, ctx):
            if isinstance(res, dict) and res.get("skip"):
                verdict = {"score": None, "valid": False, "evaluated": False,
                           "fail_class": res.get("fail_class", "screened"), "error": res.get("error"),
                           "metrics": dict(res.get("metrics") or {}), "tags": list(res.get("tags") or [])}
                verdict = _enrich(task, node_dir, verdict, ctx)
                rec = {**verdict, "raw_score": None, "elapsed_sec": round(time.time() - started, 3), "screened_by": spec}
                atomic_write_json(os.path.join(eval_dir, "score.json"), rec)
                return {**verdict, "raw_score": None, "canonical": None, "elapsed_sec": rec["elapsed_sec"]}
    if not os.path.isfile(artifact):
        verdict = {"score": None, "valid": False, "evaluated": False, "fail_class": "no_artifact",
                   "error": f"missing {task['eval_program']}", "metrics": {}, "tags": []}
        atomic_write_json(os.path.join(eval_dir, "score.json"), {**verdict, "raw_score": None, "elapsed_sec": 0.0})
        return {**verdict, "raw_score": None, "canonical": None, "elapsed_sec": 0.0}

    cmd = task["evaluate"].format(node_dir=shlex.quote(node_dir), task_dir=shlex.quote(task.root),
                                  eval_program=shlex.quote(task["eval_program"]),
                                  baseline_dir=shlex.quote(task.baseline_dir()),
                                  project_dir=shlex.quote(task.project_dir))
    timed_out = False
    exit_code = None
    stdout = stderr = ""
    try:
        proc = subprocess.run(cmd, shell=True, cwd=task.root, capture_output=True, text=True,
                              timeout=float(task["eval_timeout_sec"]),
                              env={**os.environ, "DREAMRSI_NODE_DIR": node_dir, "DREAMRSI_TASK_DIR": task.root})
        exit_code, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as e:
        timed_out = True
        stdout = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        stderr = (e.stderr or b"").decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
    with open(os.path.join(eval_dir, "stdout.txt"), "w", encoding="utf-8") as f:
        f.write(stdout[-20000:])
        if stderr:
            f.write("\n--- stderr ---\n" + stderr[-20000:])

    verdict = read_json(os.path.join(eval_dir, "score.json"))
    if verdict is None:
        for line in reversed(stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    verdict = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
    norm = _normalize(verdict, exit_code, stderr, timed_out)
    norm["tags"] = list((verdict or {}).get("tags") or []) if isinstance(verdict, dict) else []
    norm = _enrich(task, node_dir, norm, {**ctx, "stdout": stdout[-8000:], "stderr": stderr[-4000:]})
    raw = norm["score"]
    record = {**norm, "raw_score": raw, "score": task.canonical(raw), "elapsed_sec": round(time.time() - started, 3),
              "exit_code": exit_code}
    atomic_write_json(os.path.join(eval_dir, "score.json"), record)
    if norm["error"]:
        with open(os.path.join(node_dir, "error.txt"), "w", encoding="utf-8") as f:
            f.write(norm["error"])
    return {**norm, "raw_score": raw, "canonical": task.canonical(raw), "elapsed_sec": record["elapsed_sec"]}
