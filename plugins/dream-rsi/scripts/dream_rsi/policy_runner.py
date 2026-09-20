"""Run model-written policy code in a sandboxed child process (DESIGN D6).

Parent side: :func:`run_policy` builds the request, spawns ``python3 -I`` on ``_policy_child.py``
with rlimits, a minimal environment, an empty cwd, and a wall-clock timeout, and parses the JSON
result. Child side: see ``_policy_child.py``.

Result shape:
  {"status": "ok", "result": {...}}                       # replay/online finished normally
  {"status": "need_execution", "batch": [...], "round": k} # online: next batch to run
  {"status": "disqualified", "reason": "..."}              # illegal batch / gate / timeout / crash
  {"status": "error", "reason": "...", "traceback": "..."} # harness-side problem
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

from .ast_gate import check_policy_source

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
CHILD = os.path.join(PKG_DIR, "_policy_child.py")
DEFAULT_LIMITS = {"wall_sec": 30, "cpu_sec": 20, "mem_mb": 512}
NEED_EXECUTION_EXIT = 3
DISQUALIFIED_EXIT = 4


def _preexec(limits):
    def fn():
        try:
            import resource
            cpu = int(limits.get("cpu_sec", 20))
            mem = int(limits.get("mem_mb", 512)) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 2))
            if sys.platform != "darwin":   # RLIMIT_AS is unreliable on macOS
                resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
            resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        except Exception:
            pass
        try:
            os.setsid()
        except Exception:
            pass
    return fn


def run_policy(request: dict, limits: dict | None = None, python: str | None = None) -> dict:
    """``request`` keys: mode (replay|online|plan_grid), policy_source, tree (dict), workers,
    round_limit, baseline_score, executed_batches, directions, config, budget, context (plan_grid)."""
    limits = {**DEFAULT_LIMITS, **(limits or {})}
    problems = check_policy_source(request["policy_source"])
    if problems:
        return {"status": "disqualified", "reason": "ast gate: " + "; ".join(problems)}
    py = python or sys.executable or "python3"
    with tempfile.TemporaryDirectory(prefix="dreamrsi-policy-") as work:
        req_path = os.path.join(work, "request.json")
        with open(req_path, "w", encoding="utf-8") as f:
            json.dump(request, f)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONHASHSEED": "0",
               "PYTHONDONTWRITEBYTECODE": "1", "DREAMRSI_PKG": os.path.dirname(PKG_DIR)}
        try:
            proc = subprocess.run(
                [py, "-I", "-B", CHILD, req_path],
                cwd=work, env=env, capture_output=True, text=True,
                timeout=float(limits["wall_sec"]), preexec_fn=_preexec(limits),
            )
        except subprocess.TimeoutExpired:
            return {"status": "disqualified", "reason": f"policy exceeded wall clock {limits['wall_sec']}s"}
        out = proc.stdout.strip().splitlines()
        payload = None
        for line in reversed(out):
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
        if payload is None:
            return {"status": "disqualified",
                    "reason": f"policy process produced no result (exit {proc.returncode}): "
                              f"{(proc.stderr or '')[-800:]}"}
        payload.setdefault("stderr", (proc.stderr or "")[-2000:])
        return payload
