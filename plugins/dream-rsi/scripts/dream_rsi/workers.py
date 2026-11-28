"""Worker command builders: run one discovery/developer attempt as a non-interactive CLI process
of a given harness (HARNESSES.md "Worker command table")."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKERS = ("claude", "codex", "kimi", "kimi-cli", "dsh", "agy", "custom")


class WorkerError(RuntimeError):
    pass


def build_command(worker: str, prompt: str, *, project_dir: str, node_dir: str, model: str | None,
                  max_turns: int, prompt_file: str, command_template: str | None = None,
                  extra_args: list[str] | None = None) -> tuple[list[str] | str, dict]:
    """Return (argv-or-shell-string, extra kwargs for subprocess.run)."""
    extra = list(extra_args or [])
    if worker == "claude":
        cmd = ["claude", "-p", prompt, "--output-format", "json", "--permission-mode", "acceptEdits",
               "--max-turns", str(max_turns), "--allowedTools", "Read,Write,Edit,Bash,Glob,Grep",
               "--plugin-dir", PLUGIN_ROOT, "--no-chrome", "--strict-mcp-config", "--mcp-config",
               '{"mcpServers":{}}', "--add-dir", node_dir]
        if model:
            cmd += ["--model", model]
        return cmd + extra, {}
    if worker == "codex":
        last = os.path.join(node_dir, "codex_last_message.txt")
        cmd = ["codex", "exec", "--skip-git-repo-check", "-s", "workspace-write", "--ephemeral",
               "-C", project_dir, "-o", last, "--color", "never"]
        if model:
            cmd += ["-m", model]
        return cmd + extra + [prompt], {}
    if worker == "kimi":
        cmd = ["kimi"]
        if model:
            cmd += ["-m", model]
        cmd += ["-p", prompt, "--output-format", "text", "--add-dir", node_dir]
        return cmd + extra, {}
    if worker == "kimi-cli":
        cmd = ["kimi-cli", "--print", "--yolo", "--final-message-only", "-w", project_dir]
        if model:
            cmd += ["-m", model]
        cmd += ["-p", prompt]
        return cmd + extra, {}
    if worker == "dsh":
        cmd = ["dsh", "--profile", "headless"] + extra + [prompt]
        return cmd, {}
    if worker == "agy":
        # Antigravity CLI headless print mode; JSON result on stdout; no permission prompts; no turn time limit.
        cmd = ["agy", "-p", prompt, "--output-format", "json", "--dangerously-skip-permissions",
               "--print-timeout", "0", "--add-dir", node_dir]
        if model:
            cmd += ["--model", model]
        return cmd + extra, {}
    if worker == "custom":
        if not command_template:
            raise WorkerError("worker=custom requires agent.command")
        s = command_template.format(prompt_file=shlex.quote(prompt_file), node_dir=shlex.quote(node_dir),
                                    project_dir=shlex.quote(project_dir), model=shlex.quote(model or ""))
        return s, {"shell": True}
    raise WorkerError(f"unknown worker {worker!r} (choose from {WORKERS})")


def worker_available(worker: str) -> bool:
    exe = {"claude": "claude", "codex": "codex", "kimi": "kimi", "kimi-cli": "kimi-cli", "dsh": "dsh", "agy": "agy"}.get(worker)
    return True if worker == "custom" else shutil.which(exe or "") is not None


# ---------------------------------------------------------------------------- mixed worker pool (1.5.0)
def _parse_pool_items(spec) -> list:
    """``spec`` -> ``[(name, weight), ...]`` with no validation/availability check. Accepts a single
    worker name, a comma-separated string (optionally ``name:weight`` per token, e.g.
    ``"claude:2,agy:1"``), a list, or a weighted map."""
    if isinstance(spec, dict):
        items = [(str(k), int(v)) for k, v in spec.items()]
    elif isinstance(spec, (list, tuple)):
        items = [(str(w), 1) for w in spec]
    else:
        items = []
        for tok in str(spec or "claude").split(","):
            tok = tok.strip()
            if not tok:
                continue
            if ":" in tok:
                name, _, weight = tok.partition(":")
                items.append((name.strip(), int(weight.strip() or 1)))
            else:
                items.append((tok, 1))
    return items or [("claude", 1)]


def pool_names(spec) -> list:
    """Ordered worker names from ``spec`` with **no PATH availability check** — for naming purposes
    (Honcho peers, recall) where an unreachable harness must never break prompt rendering. Contrast
    with ``parse_worker_pool``, which filters by availability because it is used right before
    actually spawning a process."""
    return [n for n, _ in _parse_pool_items(spec)]


def parse_worker_pool(spec, warn=None) -> list:
    """Normalize ``agent.worker`` into ``[(name, weight), ...]``. ``spec`` is a single worker name
    (``"claude"``), a comma-separated string (``"claude,agy"`` or weighted ``"claude:2,agy:1"``), a
    list (``["claude","agy"]``), or a weighted map (``{"claude": 2, "agy": 1}``). Harnesses not on
    PATH are dropped with one warning via ``warn(msg)``; raises ``WorkerError`` if nothing is left."""
    items = _parse_pool_items(spec)
    for name, _ in items:
        if name not in WORKERS:
            raise WorkerError(f"unknown worker {name!r} (choose from {WORKERS})")
    available = [(n, w) for n, w in items if worker_available(n)]
    available_names = {n for n, _ in available}
    dropped = [n for n, _ in items if n not in available_names]
    if dropped and warn:
        warn(f"memory/worker pool: not on PATH, dropped: {', '.join(dropped)}")
    if not available:
        raise WorkerError(f"no worker in pool {items!r} is available on PATH")
    return available


def expand_pool(pool: list) -> list:
    """``[(name, weight), ...]`` -> a round-robin cycle list, e.g. ``[("claude",2),("agy",1)]`` ->
    ``["claude","claude","agy"]``. ``pick_worker(expand_pool(pool), idx)`` assigns deterministically."""
    out = []
    for name, weight in pool:
        out += [name] * max(1, int(weight))
    return out or ["claude"]


def pick_worker(expanded: list, index: int) -> str:
    return expanded[index % len(expanded)] if expanded else "claude"


def resolve_worker_spec(agent_cfg: dict, cli_worker: str | None = None, env: dict | None = None):
    """``agent.worker`` resolution order: explicit CLI/API arg > ``DREAMRSI_DEFAULT_WORKER`` env (only
    when the task's own ``worker`` is still the unmodified plugin default) > ``agent.default_worker``
    (same guard) > ``agent.worker`` as configured > ``"claude"``."""
    env = env if env is not None else os.environ
    if cli_worker:
        return cli_worker
    configured = agent_cfg.get("worker")
    unmodified = configured in (None, "claude")
    if unmodified and env.get("DREAMRSI_DEFAULT_WORKER"):
        return env["DREAMRSI_DEFAULT_WORKER"]
    if unmodified and agent_cfg.get("default_worker"):
        return agent_cfg["default_worker"]
    return configured or "claude"


def resolve_developer_worker(agent_cfg: dict) -> str:
    """Single harness for the dreaming phase: ``agent.developer_worker`` override, else the first
    entry of the configured worker pool in its original order, each checked for PATH availability
    and falling through to the next candidate if not — the SAME fallback ``engines.HeadlessEngine``
    applies before actually spawning anything. This one function is the single source of truth,
    called both to decide what to run and to label provenance (prompt render, Honcho peer, `tree.
    json`/`revision_accepted`/wiki tagging) — calling it twice must never disagree about the name.
    Never raises: if nothing configured is available, returns the first configured candidate anyway
    (naming never fails even when nothing can actually be spawned; that failure surfaces elsewhere,
    at `HeadlessEngine.__init__`'s own `parse_worker_pool` call)."""
    dw = agent_cfg.get("developer_worker")
    pool = pool_names(agent_cfg.get("worker", "claude"))
    candidates = ([dw] if dw else []) + pool
    for name in candidates:
        if worker_available(name):
            return name
    return candidates[0]


def resolve_model(agent_cfg: dict, harness: str, role: str, override: str | None = None) -> str | None:
    """Per-harness, per-role model lookup: ``override`` (explicit CLI arg) > ``agent.worker_models.
    {harness}.{role}`` > the legacy single-worker fields (``model``/``developer_model`` for the
    ``claude`` harness, ``worker_model``/``developer_worker_model`` for any other harness)."""
    if override:
        return override
    per_harness = (agent_cfg.get("worker_models") or {}).get(harness) or {}
    if role in per_harness:
        return per_harness[role]
    if harness == "claude":
        return agent_cfg.get("developer_model" if role == "developer" else "model") or agent_cfg.get("model")
    return agent_cfg.get("developer_worker_model") if role == "developer" else agent_cfg.get("worker_model")


def run_worker(worker: str, prompt_file: str, *, project_dir: str, node_dir: str, model: str | None,
               max_turns: int, timeout: float, command_template: str | None = None,
               extra_args: list[str] | None = None, env: dict | None = None,
               honcho_hooks: bool = False) -> dict:
    with open(prompt_file, "r", encoding="utf-8") as f:
        prompt = f.read()
    cmd, kw = build_command(worker, prompt, project_dir=project_dir, node_dir=node_dir, model=model,
                            max_turns=max_turns, prompt_file=prompt_file, command_template=command_template,
                            extra_args=extra_args)
    run_env = {**os.environ}
    if not honcho_hooks:
        # Live-run finding (independent review, 2026-10-26): a headless worker subprocess (claude
        # -p, agy -p, ...) inherits this process's environment, including the Honcho Claude Code
        # plugin's own hooks + ambient HONCHO_WORKSPACE_ID — for a Claude worker that means the
        # plugin records the worker's raw discovery/developer PROMPT as a message from the user's
        # own Honcho peer on every run, polluting the user's personal Honcho model with machine-
        # generated prompts (caught from a leftover session in a real workspace). dream-rsi's own
        # memory layer (memory_record.py) already records structured attempts/lessons; worker-level
        # capture is redundant. HONCHO_ENABLED=false is honored by the plugin (documented in its
        # own README: `process.env.HONCHO_ENABLED === "false"` disables it) and is a harmless no-op
        # for any harness that doesn't have the plugin wired in at all. Opt back in with task.json
        # `agent.worker_honcho_hooks: true`; `agent.worker_env` (passed as ``env`` here) is merged
        # last and always wins, so it can override even this if set explicitly.
        run_env["HONCHO_ENABLED"] = "false"
    run_env.update(env or {})
    run_env["DREAMRSI_WORKER"] = worker
    run_env["DREAMRSI_NODE_DIR"] = node_dir
    try:
        proc = subprocess.run(cmd, cwd=project_dir, capture_output=True, text=True, timeout=timeout,
                              env=run_env, **kw)
    except subprocess.TimeoutExpired:
        return {"worker": worker, "error": "timeout", "timeout": timeout}
    except FileNotFoundError as e:
        return {"worker": worker, "error": f"command not found: {e}"}
    out = {"worker": worker, "returncode": proc.returncode, "stdout_tail": (proc.stdout or "")[-4000:],
           "stderr_tail": (proc.stderr or "")[-2000:]}
    if worker in ("claude", "agy"):
        for line in reversed((proc.stdout or "").strip().splitlines()):
            if line.startswith("{"):
                try:
                    j = json.loads(line)
                    if worker == "claude":
                        out.update({k: j.get(k) for k in ("total_cost_usd", "num_turns", "session_id", "stop_reason")})
                        out["result"] = (j.get("result") or "")[:2000]
                    else:   # agy: {"conversation_id","status","response","num_turns","usage":{...}}
                        out.update({"num_turns": j.get("num_turns"), "session_id": j.get("conversation_id"),
                                    "stop_reason": j.get("status"), "usage": j.get("usage")})
                        out["result"] = (j.get("response") or "")[:2000]
                except json.JSONDecodeError:
                    pass
                break
    return out
