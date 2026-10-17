"""Run model-written policy code in a sandboxed child process (DESIGN D6).

Parent side: :func:`run_policy` builds the request, spawns ``python3 -I`` on ``_policy_child.py``
with rlimits, a minimal environment, an empty cwd, and a wall-clock timeout, and parses the JSON
result. If ``DREAMRSI_POLICY_SANDBOX`` names an executable, the child command is prefixed with it. The wrapper must
``exec`` the command it is given (so the timeout kill reaches the sandbox) and should exit 125 when it cannot
set up its sandbox; that, and any failure to start the wrapper, is reported as ``error``, never as a
disqualified policy. The wrapper must pass the environment through: the child reads its process
cap from ``DREAMRSI_CHILD_NPROC``. Child side: see ``_policy_child.py``.

Result shape:
  {"status": "ok", "result": {...}}                       # replay/online finished normally
  {"status": "need_execution", "batch": [...], "round": k} # online: next batch to run
  {"status": "disqualified", "reason": "..."}              # illegal batch / gate / timeout / crash
  {"status": "error", "reason": "...", "traceback": "..."} # harness-side problem
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

from .ast_gate import check_policy_source

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
CHILD = os.path.join(PKG_DIR, "_policy_child.py")
DEFAULT_LIMITS = {"wall_sec": 30, "cpu_sec": 20, "mem_mb": 512}
NEED_EXECUTION_EXIT = 3
DISQUALIFIED_EXIT = 4


def _preexec(limits, wrapped=False):
    def fn():
        try:
            import resource
            cpu = int(limits.get("cpu_sec", 20))
            mem = int(limits.get("mem_mb", 512)) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 2))
            if sys.platform != "darwin":   # RLIMIT_AS is unreliable on macOS
                resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
            if not wrapped:
                # Wrapped, the child applies this cap itself (DREAMRSI_CHILD_NPROC): set here it would count
                # every process of the uid and stop the wrapper's sandbox from starting.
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
        cmd = [py, "-I", "-B", CHILD, req_path]
        # Opt-in outer sandbox for the child: an executable that receives the full command, runs it with
        # the same cwd, and isolates it further (no network, no host filesystem).
        wrapper = os.environ.get("DREAMRSI_POLICY_SANDBOX", "").strip()
        if wrapper:
            wrapper = os.path.abspath(shutil.which(wrapper) or wrapper)
            if not (os.path.isfile(wrapper) and os.access(wrapper, os.X_OK)):
                return {"status": "error", "reason": f"DREAMRSI_POLICY_SANDBOX is not an executable file: {wrapper}"}
            cmd = [wrapper] + cmd
            env["DREAMRSI_CHILD_NPROC"] = "64"
        try:
            proc = subprocess.run(
                cmd,
                cwd=work, env=env, capture_output=True, text=True,
                timeout=float(limits["wall_sec"]), preexec_fn=_preexec(limits, wrapped=bool(wrapper)),
            )
        except subprocess.TimeoutExpired:
            return {"status": "disqualified", "reason": f"policy exceeded wall clock {limits['wall_sec']}s"}
        except OSError as e:
            return {"status": "error", "reason": f"cannot start the policy child ({cmd[0]}): {e}"}
        if wrapper and (proc.returncode == 125 or (proc.stderr or "").startswith("bwrap:")):
            return {"status": "error", "reason": f"policy sandbox failed to start (exit {proc.returncode}): "
                                                 f"{(proc.stderr or '')[-800:]}"}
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
