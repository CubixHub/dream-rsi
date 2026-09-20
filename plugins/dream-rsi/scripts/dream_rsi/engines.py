"""Non-session engines for ``dreamrsi run``: ``mock`` (deterministic, offline) and ``headless`` (``claude -p``).

The in-session engines (``subagents``/``teammates``/``workflow``) are performed by Claude itself
following the action returned by ``dreamrsi step``; they need nothing here.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import subprocess
import sys

from .config import Task

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def get_engine(name: str, task: Task, model: str | None = None):
    if name == "mock":
        return MockEngine(task)
    if name == "headless":
        return HeadlessEngine(task, model)
    raise ValueError(f"engine {name!r} cannot run outside a Claude Code session; use `dreamrsi step` in-session")


class MockEngine:
    """Scripted discovery agent and scripted policy developer. No LLM, fully deterministic."""

    def __init__(self, task: Task):
        self.task = task

    # discovery: hill-climb the toy vector deterministically from the parent's solution
    def discovery(self, action: dict) -> None:
        for c in action["cells"]:
            node_dir = c["node_dir"]
            prog = os.path.join(node_dir, self.task["eval_program"])
            h = int(hashlib.sha256(f"{action['iteration']}:{c['cell']}".encode()).hexdigest(), 16)
            if h % 11 == 0:      # simulated broken attempt
                with open(prog, "w") as f:
                    f.write("import json\nraise RuntimeError('simulated bug')\n")
            else:
                parent = _read_vec(os.path.join(c.get("node_dir"), self.task["eval_program"]))  # copied parent workspace
                vec = list(parent) if parent else [0.0] * 5
                i = (h >> 8) % len(vec)
                step = ((h >> 16) % 7 - 3) * 0.5 or 0.5
                vec[i] = round(vec[i] + step, 3)
                with open(prog, "w") as f:
                    f.write("import json\nprint(json.dumps({'x': %s}))\n" % json.dumps(vec))
            with open(os.path.join(node_dir, "proposal.md"), "w") as f:
                f.write(f"# mock proposal {c['cell']}\n\nDeterministic perturbation of the parent vector.\n")
            open(os.path.join(node_dir, "AGENT_DONE"), "w").close()

    # developer: cycle through a small library of alternative policies
    def developer(self, action: dict) -> None:
        lib = os.path.join(PLUGIN_ROOT, "templates", "mock_policies")
        names = sorted(n for n in os.listdir(lib) if n.endswith(".py"))
        for i, out in enumerate(action["output_files"]):
            v = int(action["version"][1:])
            src = os.path.join(lib, names[(v - 1 + i) % len(names)])
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(src, out)


def _read_vec(path: str):
    try:
        out = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=10)
        for line in reversed(out.stdout.strip().splitlines()):
            if line.startswith("{"):
                return json.loads(line).get("x")
    except Exception:  # noqa: BLE001
        return None
    return None


class HeadlessEngine:
    """Runs each agent as ``claude -p`` in the node workspace. Requires the claude CLI on PATH."""

    def __init__(self, task: Task, model: str | None = None):
        self.task = task
        self.model = model or task["agent"]["model"]
        self.dev_model = task["agent"].get("developer_model", self.model)
        self.max_turns = int(task["agent"].get("max_turns", 40))

    def _claude(self, prompt: str, cwd: str, model: str, add_dirs: list[str]) -> dict:
        cmd = ["claude", "-p", prompt, "--output-format", "json", "--model", model,
               "--permission-mode", "acceptEdits", "--max-turns", str(self.max_turns),
               "--allowedTools", "Read,Write,Edit,Bash,Glob,Grep", "--plugin-dir", PLUGIN_ROOT,
               "--no-chrome", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']
        # --strict-mcp-config drops the user's MCP servers from the worker's context (they are not needed
        # for an attempt and would otherwise dominate the prompt cost).
        for d in add_dirs:
            cmd += ["--add-dir", d]
        try:
            proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=3600)
            try:
                return json.loads(proc.stdout.strip().splitlines()[-1])
            except Exception:  # noqa: BLE001
                return {"error": proc.stderr[-1000:], "stdout": proc.stdout[-1000:]}
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}

    def discovery(self, action: dict) -> None:
        def one(c):
            with open(c["prompt_file"], "r", encoding="utf-8") as f:
                prompt = f.read()
            r = self._claude(prompt, c["node_dir"], self.model, [self.task.root])
            with open(os.path.join(c["node_dir"], "agent_result.json"), "w") as f:
                json.dump(r, f, indent=2, default=str)
            return c["cell"]
        with cf.ThreadPoolExecutor(max_workers=max(1, self.task.workers)) as ex:
            list(ex.map(one, action["cells"]))

    def developer(self, action: dict) -> None:
        with open(action["prompt_file"], "r", encoding="utf-8") as f:
            prompt = f.read()

        def one(out):
            r = self._claude(prompt + f"\n\nWrite the module to exactly this path: {out}", os.path.dirname(out),
                             self.dev_model, [self.task.root])
            with open(out + ".agent_result.json", "w") as f:
                json.dump(r, f, indent=2, default=str)
        with cf.ThreadPoolExecutor(max_workers=len(action["output_files"])) as ex:
            list(ex.map(one, action["output_files"]))
