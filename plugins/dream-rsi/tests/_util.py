"""Shared helpers for the dream_rsi test suite (not a test module itself).

Not named ``test_*`` so ``unittest discover`` never collects it directly; it is imported
by the actual test modules that live alongside it in this directory.
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # plugins/dream-rsi
TEMPLATES_DIR = os.path.join(PKG_ROOT, "templates")
EXAMPLES_DIR = os.path.join(PKG_ROOT, "examples")
TOY_TASK_DIR = os.path.join(EXAMPLES_DIR, "toy-task")

from dream_rsi import cli  # noqa: E402
from dream_rsi.config import Task  # noqa: E402
from dream_rsi.state import State  # noqa: E402


def make_temp_dir(prefix="dreamrsi-test-"):
    return tempfile.mkdtemp(prefix=prefix)


def init_toy_task(root: str, workers=2, rounds=2, replay_rounds=2, revisions=2, beta_sweep=None,
                  extra_argv=None) -> Task:
    """``dreamrsi init --from-example toy-task`` into ``root`` via the real CLI entry point."""
    argv = ["--root", root, "init", "--from-example", "toy-task", "--engine", "mock",
            "--workers", str(workers), "--rounds", str(rounds), "--replay-rounds", str(replay_rounds),
            "--revisions", str(revisions)]
    if extra_argv:
        argv += extra_argv
    with contextlib.redirect_stdout(io.StringIO()):
        rc = cli.main(argv)
    if rc != 0:
        raise AssertionError(f"dreamrsi init failed with exit code {rc}")
    task = Task.load(root)
    if beta_sweep is not None:
        # keep the beta sweep tiny in tests: it multiplies subprocess spawns per version×world.
        task.data["beta_sweep"] = list(beta_sweep)
    # Hermetic by default (self-discovered 2026-10-26: a real local Honcho/LLM Wiki reachable at the
    # default ports, combined with ambient HONCHO_WORKSPACE_ID/HONCHO_WORKSPACE env vars from whatever
    # project the test happens to run inside, made "auto"-enabled memory recall/record write real
    # session/message data into a real Honcho workspace during ordinary test runs). Tests that
    # exercise the memory layer itself must opt back in against a local stub server, never a real one.
    task.data["memory"]["honcho"]["recall_enabled"] = False
    task.data["memory"]["honcho"]["record_enabled"] = False
    task.data["memory"]["llm_wiki"]["enabled"] = False
    task.data["memory"]["cognee"]["enabled"] = False
    task.data["memory"]["cognee"]["write"] = "off"
    task.save()
    return task


def fresh_state(task: Task) -> State:
    return State(task.state_file())


def drive(task: Task, st: State, engine, max_steps=200, stop_actions=("done",)):
    """Run ``compute_step`` in a loop, using ``engine`` to service spawn_discovery/spawn_developer.

    Returns the list of actions produced, stopping once an action in ``stop_actions`` is returned
    (inclusive) or ``max_steps`` is exhausted.
    """
    actions = []
    for _ in range(max_steps):
        action = cli.compute_step(task, st, dry=False, force=False)
        actions.append(action)
        a = action["action"]
        if a in stop_actions:
            return actions
        if a == "spawn_discovery":
            engine.discovery(action)
        elif a == "spawn_developer":
            engine.developer(action)
        else:
            raise AssertionError(f"unexpected step action {a!r}: {action}")
    raise AssertionError(f"drive() did not reach {stop_actions} within {max_steps} steps")


def listing(root: str) -> list:
    """Sorted relative file listing of ``root`` (files only), for before/after dry-run comparisons."""
    out = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(dirpath, f), root))
    return sorted(out)


def rmtree(path: str):
    shutil.rmtree(path, ignore_errors=True)
