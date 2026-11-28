"""Headless execution: run the DiscoveryRSI loop with a non-interactive CLI worker (agy by
default) instead of an orchestrating Claude Code session. Reuses ``dream_rsi.workers`` verbatim
(the same ``claude|codex|kimi|kimi-cli|dsh|agy|custom`` command builders dream-rsi uses, including
the harness/worker-command table and the mixed worker pool the memory branch adds).

Two entry points:

* :func:`run_headless` -- the full loop, for ``discoveryrsi run --worker <w>`` (mirrors
  ``dream_rsi.engines.HeadlessEngine`` / ``dream_rsi.cli.cmd_run``).
* :func:`run_isolated_research` -- a small, self-contained sub-run used as harness.py's injected
  ``run_research`` callback for matched development-evaluation acceptance. Isolated: it creates
  its own ``.discovery-rsi``-shaped directory under the parent run's ``harness/`` folder, with
  ``harness_replay`` forced off (so acceptance evaluation never recurses into another acceptance
  evaluation) and a small ``rounds``/``target_cycles`` budget, and never touches the parent run's
  own records.
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import os
import shutil

from dream_rsi.workers import run_worker, worker_available, WorkerError
from dream_rsi.tree import atomic_write_json

from .config import Task, RUN_DIRNAME
from . import state as S

import hashlib
import json as _json


def _mock_output(role: str, cell_id: str) -> dict:
    """Deterministic, schema-valid stub output -- no subprocess, no network (tests / selftest /
    harness dev-eval sub-runs driven recursively with worker=mock)."""
    h = int(hashlib.sha256(cell_id.encode()).hexdigest(), 16)
    if role == "lead":
        return {"directions": [{"operation": "generate", "parents": [], "assignment": "generation",
                                "brief": f"mock direction for {cell_id}"}],
                "rationale": "mock"}
    if role in ("generation", "evolution"):
        return {"claim": f"mock claim {cell_id}", "investigation_plan": "mock investigation plan",
                "decision_criteria": {"support": "mock support", "weaken": "mock weaken", "unclear": "mock unclear"},
                "alternative_explanations": ["mock alternative"], "evidence": [], "revision_note": "mock"}
    if role == "critique":
        outcome = ("a", "b", "tie")[h % 3]
        return {"outcome": outcome, "rubric": {"importance": 1 + (h % 4)}, "design_flaw": "none", "rationale": "mock"}
    if role == "progress":
        judgment = ("progress", "necessary_repair", "repetition")[h % 3]
        return {"judgment": judgment, "rationale": "mock"}
    if role == "compiler":
        return {"population_or_system": "mock", "comparison": "mock", "discriminating_outcomes": {},
                "alternative_explanations": [], "inputs": {}, "environment": {}, "required_outputs": ["mock"],
                "verification": ["mock"], "unavailable_dependencies": []}
    if role == "harness_editor":
        return {"patches": [], "rationale": "mock: no changes proposed"}
    raise ValueError(f"no mock output for role {role!r}")


def _run_cells(task: Task, cells: list[dict], model_override: str | None, timeout: float,
              command_template: str | None, extra_args: list[str] | None) -> None:
    """Each cell already carries the harness ``state.py`` assigned it (round-robin within its
    batch, mirroring ``dream_rsi.rollout.materialize_batch`` -- see state.py's ``_spawn_action``),
    so this just executes that assignment; it never re-decides which harness runs which cell."""
    def one(c):
        harness = c.get("harness") or "claude"
        if harness == "mock":
            atomic_write_json(c["output_file"], _mock_output(c["role"], c["id"]))
            return
        node_dir = os.path.dirname(c["output_file"])
        r = run_worker(harness, c["prompt_file"], project_dir=task.project_dir, node_dir=node_dir,
                       model=model_override or c.get("model"), max_turns=c.get("max_turns", 20),
                       timeout=timeout, command_template=command_template, extra_args=extra_args)
        with open(c["output_file"] + ".agent_result.json", "w", encoding="utf-8") as f:
            _json.dump(r, f, indent=2, default=str)
    with cf.ThreadPoolExecutor(max_workers=max(1, len(cells))) as ex:
        list(ex.map(one, cells))


def run_headless(task: Task, worker: str | None = None, model: str | None = None, max_steps: int = 2000,
                 quiet: bool = False) -> dict:
    """Drive the full loop (all cycles) with headless worker processes. Returns the final report action.

    Forces ``agent.engine = "headless"`` in memory (never persisted) for the duration of this call
    so ``state.py``'s per-cell harness assignment actually expands the configured pool instead of
    forcing every cell to "claude" (the in-session default, see ``Task.worker_pool_expanded``). An
    explicit ``worker`` argument (``discoveryrsi run --worker <spec>``) overrides ``agent.worker``
    the same way, also in memory only.
    """
    def warn(msg):
        from dream_rsi.state import log_event
        log_event(task.log_file(), "memory_warning", message=msg)
    task.data.setdefault("agent", {})
    task.data["agent"]["engine"] = "headless"
    if worker:
        task.data["agent"]["worker"] = worker
    task.worker_pool(warn=warn)   # validate availability up front (raises WorkerError early, not mid-batch)
    timeout = float(task["agent"]["worker_timeout_sec"])
    template = task["agent"].get("command")
    extra = list(task["agent"].get("worker_args") or [])
    steps = 0
    while steps < max_steps:
        steps += 1
        action = S.compute_step(task, dry=False, force=False)
        a = action["action"]
        if not quiet:
            print(f"[discoveryrsi step {steps}] {a} cycle={action.get('cycle')} round={action.get('round')}")
        if a == "done":
            return action
        if a == "spawn_roles":
            _run_cells(task, action["cells"], model, timeout, template, extra)
        elif a == "busy":
            import time as _t
            _t.sleep(float(action.get("retry_after_sec", 5)))
            steps -= 1
        else:
            raise RuntimeError(f"unexpected action {a} from headless run")
    raise RuntimeError("discoveryrsi run: max steps exceeded")


def run_isolated_research(prompts_dir: str, sub_root: str, questions: list[str], rounds: int,
                          base_task: Task | None = None) -> Task:
    """Harness.accept's injected ``run_research`` callback (see harness.py's docstring)."""
    shutil.rmtree(sub_root, ignore_errors=True)
    os.makedirs(sub_root, exist_ok=True)
    qfile = "question.md"
    with open(os.path.join(sub_root, qfile), "w", encoding="utf-8") as f:
        f.write("\n".join(questions) + "\n")
    data = copy.deepcopy(base_task.data) if base_task is not None else {}
    data.update({"question_file": qfile, "rounds": max(1, int(rounds)), "select_top_n": 1,
                "fanout": min(2, int(data.get("fanout", 2) or 2)), "critique_pairs": 1})
    data.setdefault("harness_replay", {})
    data["harness_replay"]["enabled"] = False     # never recurse into another acceptance evaluation
    data.setdefault("memory", {})
    data["memory"] = {"honcho": {"enabled": False}, "llm_wiki": {"enabled": False}, "cognee": {"enabled": False},
                      "recall": {"max_chars": 0}}   # dev-eval sub-runs never touch real memory
    atomic_write_json(os.path.join(sub_root, "task.json"), data)
    sub_task = Task.load(sub_root)
    # Pin the harness version this sub-run exercises to the given prompts_dir by copying it in as v000.
    v0 = sub_task.harness_version_dir(0)
    shutil.rmtree(v0, ignore_errors=True)
    shutil.copytree(prompts_dir, v0)
    atomic_write_json(sub_task.path("harness", "current.json"), {"version": 0})
    run_headless(sub_task, max_steps=500, quiet=True)   # inherits agent.worker from base_task
    return sub_task
