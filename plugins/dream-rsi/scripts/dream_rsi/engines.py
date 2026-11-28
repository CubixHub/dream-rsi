"""Non-session engines for ``dreamrsi run``: ``mock`` (deterministic, offline) and ``headless``
(one CLI worker process per attempt; worker = claude|codex|kimi|kimi-cli|dsh|agy|custom, see workers.py).

The in-session engines (``subagents``/``teammates``/``workflow``) are performed by the harness's own
agent following the action returned by ``dreamrsi step``; they need nothing here.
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
from . import workers as W
from .workers import run_worker

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def get_engine(name: str, task: Task, model: str | None = None, worker: str | None = None):
    if name == "mock":
        return MockEngine(task)
    if name == "headless":
        return HeadlessEngine(task, model=model, worker=worker)
    raise ValueError(f"engine {name!r} cannot run outside an agent session; use `dreamrsi step` in-session")


class MockEngine:
    """Scripted discovery agent and scripted policy developer. No LLM, fully deterministic."""

    def __init__(self, task: Task):
        self.task = task

    def discovery(self, action: dict) -> None:
        for c in action["cells"]:
            node_dir = c["node_dir"]
            prog = os.path.join(node_dir, self.task["eval_program"])
            h = int(hashlib.sha256(f"{action['iteration']}:{c['cell']}".encode()).hexdigest(), 16)
            if h % 11 == 0:      # simulated broken attempt
                with open(prog, "w") as f:
                    f.write("import json\nraise RuntimeError('simulated bug')\n")
            else:
                parent = _read_vec(os.path.join(c.get("node_dir"), self.task["eval_program"]))
                vec = list(parent) if parent else [0.0] * 5
                i = (h >> 8) % len(vec)
                step = ((h >> 16) % 7 - 3) * 0.5 or 0.5
                vec[i] = round(vec[i] + step, 3)
                with open(prog, "w") as f:
                    f.write("import json\nprint(json.dumps({'x': %s}))\n" % json.dumps(vec))
            with open(os.path.join(node_dir, "proposal.md"), "w") as f:
                f.write(f"# mock proposal {c['cell']}\n\nDeterministic perturbation of the parent vector.\n")
            open(os.path.join(node_dir, "AGENT_DONE"), "w").close()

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
    """Runs each attempt as one non-interactive CLI process of the chosen worker harness.

    Mixed worker pool (1.5.0): ``agent.worker`` may name a single harness, a comma-separated list, a
    list, or a weighted map. Discovery cells are assigned a harness by ``rollout.materialize_batch``
    (stamped on each cell as ``harness``/``harness_model``, the single source of truth also used for
    recall and the recorded ``tree.json`` provenance) — this engine *uses* that assignment rather than
    recomputing its own, so what gets spawned always matches what gets recorded. The single developer
    harness is ``agent.developer_worker`` or the pool's first entry.
    """

    def __init__(self, task: Task, model: str | None = None, worker: str | None = None):
        self.task = task
        a = task["agent"]
        spec = worker or a.get("worker") or "claude"
        self.pool = W.parse_worker_pool(spec)   # availability-checked; raises if nothing usable
        self.model_override = model
        # resolve_developer_worker does its own availability fallback (and is the same function
        # dream.py/memory_record.py call to label provenance) so recorded attribution always matches
        # what actually runs — see its docstring. Blocker fix (independent review, 2026-10-26).
        self.dev_harness = W.resolve_developer_worker(a)
        self.max_turns = int(a.get("max_turns", 40))
        self.timeout = float(a.get("worker_timeout_sec", 3600))
        self.template = a.get("command")
        self.extra = list(a.get("worker_args") or [])
        self.agent_cfg = a

    def _run(self, harness: str, prompt_file: str, node_dir: str, model: str | None) -> dict:
        r = run_worker(harness, prompt_file, project_dir=self.task.project_dir, node_dir=node_dir,
                       model=model, max_turns=self.max_turns, timeout=self.timeout,
                       command_template=self.template, extra_args=self.extra,
                       env=self.agent_cfg.get("worker_env"),
                       honcho_hooks=bool(self.agent_cfg.get("worker_honcho_hooks", False)))
        r["model_requested"] = model
        return r

    def discovery(self, action: dict) -> None:
        expanded = W.expand_pool(self.pool)

        def one(idx_c):
            idx, c = idx_c
            harness = c.get("harness") or W.pick_worker(expanded, idx)
            model = self.model_override or c.get("harness_model") or W.resolve_model(self.agent_cfg, harness, "discovery")
            r = self._run(harness, c["prompt_file"], c["node_dir"], model)
            with open(os.path.join(c["node_dir"], "agent_result.json"), "w") as f:
                json.dump(r, f, indent=2, default=str)
            return c["cell"]
        with cf.ThreadPoolExecutor(max_workers=max(1, self.task.workers)) as ex:
            list(ex.map(one, enumerate(action["cells"])))

    def developer(self, action: dict) -> None:
        model = self.model_override or W.resolve_model(self.agent_cfg, self.dev_harness, "developer")

        def one(out):
            vdir = os.path.dirname(out)
            pf = os.path.join(vdir, "PROMPT.for-" + os.path.basename(out) + ".md")
            with open(action["prompt_file"], "r", encoding="utf-8") as f:
                prompt = f.read()
            with open(pf, "w", encoding="utf-8") as f:
                f.write(prompt + f"\n\nWrite the module to exactly this path: {out}\n")
            r = self._run(self.dev_harness, pf, vdir, model)
            with open(out + ".agent_result.json", "w") as f:
                json.dump(r, f, indent=2, default=str)
        with cf.ThreadPoolExecutor(max_workers=len(action["output_files"])) as ex:
            list(ex.map(one, action["output_files"]))
