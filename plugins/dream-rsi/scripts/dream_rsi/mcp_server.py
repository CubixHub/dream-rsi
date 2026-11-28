"""Stdio MCP server exposing the Dream-RSI loop as tools (HARNESSES.md "MCP server").

Protocol: newline-delimited JSON-RPC 2.0 over stdin/stdout; MCP methods ``initialize``, ``ping``,
``tools/list``, ``tools/call``; notifications are acknowledged silently. Stdlib only.
Every tool shells out to the ``dreamrsi`` CLI so that state handling is identical to the CLI path.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid

from .config import find_run_dir, RUN_DIRNAME

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DREAMRSI = os.path.join(PLUGIN_ROOT, "bin", "dreamrsi")
PROTOCOL_FILE = os.path.join(PLUGIN_ROOT, "skills", "dream-rsi", "references", "operator-protocol.md")
SERVER_INFO = {"name": "dream-rsi", "version": "1.2.1"}
_JOBS: dict[str, dict] = {}


def _root_args(a: dict) -> tuple[list[str], str | None]:
    root = a.get("root")
    if not root and a.get("project_dir"):
        root = os.path.join(a["project_dir"], RUN_DIRNAME)
    if not root:
        root = find_run_dir(os.getcwd())
    if root and not os.path.isfile(os.path.join(root, "task.json")):
        return [], None
    return (["--root", root] if root else []), root


def _run(args: list[str], root_args: list[str], timeout: float = 600) -> str:
    cmd = [DREAMRSI] + root_args + args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"error: `{' '.join(args)}` timed out after {timeout}s"
    out = (p.stdout or "")
    if p.returncode != 0:
        out = f"error: `dreamrsi {' '.join(args)}` failed (exit {p.returncode}): " + (p.stderr or "")[-2000:].strip() + ("\n" + out if out.strip() else "")
    return out.strip() or "(no output)"


TOOLS = [
    {"name": "dreamrsi_protocol", "description": "Return the Dream-RSI operator protocol: how an orchestrating agent drives the loop with `dreamrsi_step` and its own subagents.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dreamrsi_init", "description": "Scaffold a `.dream-rsi/` run directory in project_dir (task.json, problem.md, evaluator template, baseline, baseline policy). Use from_example='toy-task' for a demo.",
     "inputSchema": {"type": "object", "properties": {
         "project_dir": {"type": "string", "description": "project directory (default: server cwd)"},
         "from_example": {"type": "string"}, "name": {"type": "string"}, "workers": {"type": "integer"},
         "rounds": {"type": "integer"}, "revisions": {"type": "integer"},
         "worker": {"type": "string", "description": "headless worker harness: claude|codex|kimi|kimi-cli|dsh|agy|custom"},
         "force": {"type": "boolean"}}}},
    {"name": "dreamrsi_step", "description": "Advance the Dream-RSI loop: performs the deterministic work (record evaluated attempts, freeze the world, replay, select) and returns the ONE action to perform next: spawn_discovery (spawn one discovery agent per listed cell, in parallel, each given the contents of its prompt_file; when all finished call dreamrsi_step again), spawn_developer (spawn a policy-developer agent with prompt_file writing to output_files), evaluating (a detached evaluator is scoring finished attempts: wait retry_after_sec and call again; never re-run evaluations yourself), busy (another step is running: wait 5 s), or done. Evaluation is never done inside this call unless block=true, so it returns within seconds.",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                      "dry": {"type": "boolean"}, "force": {"type": "boolean"},
                                                      "block": {"type": "boolean", "description": "evaluate inline (may take minutes); default false"},
                                                      "format": {"type": "string", "enum": ["json", "prompt"]},
                                                      "target_iterations": {"type": "integer"}}}},
    {"name": "dreamrsi_evaluate", "description": "Evaluate finished attempts of the pending batch now (parallel, idempotent). With detach=true starts a background evaluator and returns its status; otherwise blocks. Optional cells list limits it to specific cells (e.g. evaluate each attempt as soon as it finishes).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                      "cells": {"type": "array", "items": {"type": "string"}},
                                                      "detach": {"type": "boolean"}, "parallelism": {"type": "integer"}}}},
    {"name": "dreamrsi_status", "description": "Current run state (iteration, phase, pending batch, dream versions).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"}, "brief": {"type": "boolean"}}}},
    {"name": "dreamrsi_report", "description": "Markdown report: per-iteration results, cost split, selections, best artifact.",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"}}}},
    {"name": "dreamrsi_replay", "description": "Replay a policy file over one recorded world (zero agent calls) and return its Equation-1 score and trajectory.",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                      "policy": {"type": "string"}, "world": {"type": "string"}, "beta": {"type": "number"}},
                     "required": ["policy", "world"]}},
    {"name": "dreamrsi_loop", "description": "Arm/disarm the self-continuation marker used by Stop hooks (start|stop|status).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                      "action": {"type": "string", "enum": ["start", "stop", "status"]},
                                                      "iterations": {"type": "integer"}, "session_id": {"type": "string"}},
                     "required": ["action"]}},
    {"name": "dreamrsi_run_start", "description": "Run the whole loop in the background with headless CLI workers (worker = claude|codex|kimi|kimi-cli|dsh|agy|custom or mock). Returns a job id; poll with dreamrsi_run_status.",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                      "iterations": {"type": "integer"}, "engine": {"type": "string", "enum": ["headless", "mock"]},
                                                      "worker": {"type": "string"}, "model": {"type": "string"}}}},
    {"name": "dreamrsi_run_status", "description": "Status and log tail of a background run started with dreamrsi_run_start.",
     "inputSchema": {"type": "object", "properties": {"job": {"type": "string"}}, "required": ["job"]}},
]

# DiscoveryRSI (docs/DISCOVERY-RSI.md) adds its own tools to this same server; kept as a separable
# import so this file's diff for that feature is just these three lines plus the merge below.
try:
    from discovery_rsi import mcp_tools as _discoveryrsi_mcp
    TOOLS = TOOLS + _discoveryrsi_mcp.TOOLS
except ImportError:
    _discoveryrsi_mcp = None


def call_tool(name: str, a: dict) -> str:
    a = dict(a or {})
    if _discoveryrsi_mcp is not None and name.startswith("discoveryrsi_"):
        return _discoveryrsi_mcp.call_tool(name, a)
    if name == "dreamrsi_protocol":
        try:
            with open(PROTOCOL_FILE, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            return "operator protocol: loop { step; spawn agents listed; wait; } until done"
    if name == "dreamrsi_init":
        proj = a.get("project_dir") or os.getcwd()
        args = ["init"]
        for k, flag in (("from_example", "--from-example"), ("name", "--name"), ("workers", "--workers"),
                        ("rounds", "--rounds"), ("revisions", "--revisions")):
            if a.get(k) is not None:
                args += [flag, str(a[k])]
        if a.get("worker"):
            args += ["--engine", "headless", "--worker", a["worker"]]
        if a.get("force"):
            args.append("--force")
        return _run(args, ["--root", os.path.join(proj, RUN_DIRNAME)])
    ra, root = _root_args(a)
    if not root and name != "dreamrsi_run_status":
        return f"error: no {RUN_DIRNAME}/task.json found; pass project_dir or run dreamrsi_init"
    if name == "dreamrsi_step":
        args = ["step", "--format", a.get("format", "json")]
        if not a.get("block"):
            args.append("--async")
        if a.get("dry"):
            args.append("--dry")
        if a.get("force"):
            args.append("--force")
        if a.get("target_iterations"):
            args += ["--target", str(a["target_iterations"])]
        return _run(args, ra, timeout=1800)
    if name == "dreamrsi_evaluate":
        args = ["evaluate"] + list(a.get("cells") or [])
        if not a.get("cells"):
            args.append("--pending")
        if a.get("detach"):
            args.append("--detach")
        if a.get("parallelism"):
            args += ["--parallelism", str(a["parallelism"])]
        return _run(args, ra, timeout=float(a.get("timeout_sec", 7200)))
    if name == "dreamrsi_status":
        return _run(["status"] + (["--brief"] if a.get("brief") else []), ra)
    if name == "dreamrsi_report":
        return _run(["report"], ra)
    if name == "dreamrsi_replay":
        args = ["replay", "--policy", a["policy"], "--world", a["world"]]
        if a.get("beta") is not None:
            args += ["--beta", str(a["beta"])]
        return _run(args, ra)
    if name == "dreamrsi_loop":
        act = a["action"]
        args = ["loop", act]
        if act == "start":
            args += ["--iterations", str(a.get("iterations", 1))]
            if a.get("session_id"):
                args += ["--session-id", a["session_id"]]
        return _run(args, ra)
    if name == "dreamrsi_run_start":
        job = uuid.uuid4().hex[:8]
        args = ["run", "--iterations", str(a.get("iterations", 1)), "--engine", a.get("engine", "headless"), "--quiet"]
        if a.get("worker"):
            args += ["--worker", a["worker"]]
        if a.get("model"):
            args += ["--model", a["model"]]
        log_path = os.path.join(root, f"mcp-run-{job}.log")
        rec = {"job": job, "status": "running", "log": log_path, "args": args, "root": root}
        _JOBS[job] = rec

        def target():
            with open(log_path, "w", encoding="utf-8") as lf:
                p = subprocess.run([DREAMRSI] + ra + args, stdout=lf, stderr=subprocess.STDOUT, text=True)
            rec["status"] = "done" if p.returncode == 0 else f"failed (exit {p.returncode})"
        threading.Thread(target=target, daemon=True).start()
        return json.dumps({"job": job, "status": "running", "log": log_path, "poll": "dreamrsi_run_status"})
    if name == "dreamrsi_run_status":
        rec = _JOBS.get(a.get("job", ""))
        if not rec:
            return "error: unknown job"
        tail = ""
        try:
            with open(rec["log"], "r", encoding="utf-8") as f:
                tail = f.read()[-3000:]
        except OSError:
            pass
        return json.dumps({**rec, "log_tail": tail})
    return f"error: unknown tool {name}"


def serve(stdin=None, stdout=None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout

    def send(obj):
        stdout.write(json.dumps(obj) + "\n")
        stdout.flush()

    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}
        if mid is None:          # notification
            continue
        try:
            if method == "initialize":
                result = {"protocolVersion": params.get("protocolVersion", "2025-03-26"),
                          "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO,
                          "instructions": "Dream-RSI loop tools. Call dreamrsi_protocol first if you are orchestrating a run."}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                text = call_tool(params.get("name", ""), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": text}], "isError": text.startswith("error:")}
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        except Exception as e:  # noqa: BLE001
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": f"{type(e).__name__}: {e}"}})


if __name__ == "__main__":
    serve()
