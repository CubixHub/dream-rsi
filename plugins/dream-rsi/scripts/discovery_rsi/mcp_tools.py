"""MCP tool definitions for the DiscoveryRSI loop, added to the plugin's existing stdio MCP server
(``dream_rsi/mcp_server.py``) with a small, separable diff -- see that file's ``_EXTRA_TOOL_MODULES``.
Every tool shells out to the ``discoveryrsi`` CLI, exactly like dream-rsi's own tools do to
``dreamrsi``, so state handling is identical to the CLI path.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from .config import find_run_dir, RUN_DIRNAME

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DISCOVERYRSI = os.path.join(PLUGIN_ROOT, "bin", "discoveryrsi")


def _root_args(a: dict) -> tuple[list[str], str | None]:
    root = a.get("root")
    if not root and a.get("project_dir"):
        root = os.path.join(a["project_dir"], RUN_DIRNAME)
    if not root:
        root = find_run_dir(os.getcwd())
    if root and not os.path.isfile(os.path.join(root, "task.json")):
        return [], None
    return (["--root", root] if root else []), root


def _run(args: list[str], root_args: list[str], timeout: float = 1800) -> str:
    cmd = [DISCOVERYRSI] + root_args + args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"error: `{' '.join(args)}` timed out after {timeout}s"
    out = (p.stdout or "")
    if p.returncode != 0:
        out = f"error: `discoveryrsi {' '.join(args)}` failed (exit {p.returncode}): " + (p.stderr or "")[-2000:].strip() + ("\n" + out if out.strip() else "")
    return out.strip() or "(no output)"


TOOLS = [
    {"name": "discoveryrsi_init", "description": "Scaffold a `.discovery-rsi/` run directory (question.md, task.json). Default worker/model is agy.",
     "inputSchema": {"type": "object", "properties": {"project_dir": {"type": "string"}, "name": {"type": "string"},
                                                       "worker": {"type": "string"}, "rounds": {"type": "integer"},
                                                       "fanout": {"type": "integer"}, "from_example": {"type": "string"},
                                                       "force": {"type": "boolean"}}}},
    {"name": "discoveryrsi_step", "description": "Advance the DiscoveryRSI loop: performs deterministic DAG/credit/replay bookkeeping and returns the ONE action to perform next (spawn_roles: spawn one agent per listed cell in one message, background, wait, then call again; done; busy).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                       "dry": {"type": "boolean"}, "force": {"type": "boolean"},
                                                       "format": {"type": "string", "enum": ["json", "prompt"]},
                                                       "target_cycles": {"type": "integer"}}}},
    {"name": "discoveryrsi_status", "description": "Current run state (cycle, phase, substep, node/compiled counts).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"}, "brief": {"type": "boolean"}}}},
    {"name": "discoveryrsi_report", "description": "Markdown summary of the run so far.",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"}}}},
    {"name": "discoveryrsi_credit", "description": "Print the current hypothesis credit ledger (pure-python, zero agent calls).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"}}}},
    {"name": "discoveryrsi_export_sft", "description": "Write credit-weighted JSONL (history transcript paths + weights + supervised spans) for anyone who later wants to fine-tune. This plugin does not train.",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                       "out": {"type": "string"}}, "required": ["out"]}},
    {"name": "discoveryrsi_export_wiki", "description": "Write selected hypotheses as LLM Wiki query (default) or thesis pages (files on disk only; never registers/embeds them).",
     "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "project_dir": {"type": "string"},
                                                       "wiki": {"type": "string"}, "top_n": {"type": "integer"},
                                                       "page_type": {"type": "string", "enum": ["query", "thesis"]}}, "required": ["wiki"]}},
]


def call_tool(name: str, a: dict) -> str:
    a = dict(a or {})
    if name == "discoveryrsi_init":
        proj = a.get("project_dir") or os.getcwd()
        args = ["init"]
        for k, flag in (("from_example", "--from-example"), ("name", "--name"), ("worker", "--worker"),
                        ("rounds", "--rounds"), ("fanout", "--fanout")):
            if a.get(k) is not None:
                args += [flag, str(a[k])]
        if a.get("force"):
            args.append("--force")
        return _run(args, ["--root", os.path.join(proj, RUN_DIRNAME)])
    ra, root = _root_args(a)
    if not root:
        return f"error: no {RUN_DIRNAME}/task.json found; pass project_dir or run discoveryrsi_init"
    if name == "discoveryrsi_step":
        args = ["step", "--format", a.get("format", "json")]
        if a.get("dry"):
            args.append("--dry")
        if a.get("force"):
            args.append("--force")
        if a.get("target_cycles"):
            args += ["--target", str(a["target_cycles"])]
        return _run(args, ra)
    if name == "discoveryrsi_status":
        return _run(["status"] + (["--brief"] if a.get("brief") else []), ra)
    if name == "discoveryrsi_report":
        return _run(["report"], ra)
    if name == "discoveryrsi_credit":
        return _run(["credit"], ra)
    if name == "discoveryrsi_export_sft":
        return _run(["export-sft", "--out", a["out"]], ra)
    if name == "discoveryrsi_export_wiki":
        args = ["export-wiki", "--wiki", a["wiki"]]
        if a.get("top_n"):
            args += ["--top-n", str(a["top_n"])]
        if a.get("page_type"):
            args += ["--page-type", str(a["page_type"])]
        return _run(args, ra)
    return f"error: unknown tool {name}"


def serve_standalone() -> None:
    """Minimal standalone stdio MCP server exposing only these tools (``discoveryrsi mcp``). The
    merged server is ``dream_rsi``'s own (``dreamrsi mcp``), which includes these tools too."""
    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    for line in sys.stdin:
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
        if mid is None:
            continue
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-03-26"), "capabilities": {"tools": {}},
                      "serverInfo": {"name": "discovery-rsi", "version": "0.1.0"}}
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
