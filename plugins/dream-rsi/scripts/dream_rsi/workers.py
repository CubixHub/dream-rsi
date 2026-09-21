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


def run_worker(worker: str, prompt_file: str, *, project_dir: str, node_dir: str, model: str | None,
               max_turns: int, timeout: float, command_template: str | None = None,
               extra_args: list[str] | None = None, env: dict | None = None) -> dict:
    with open(prompt_file, "r", encoding="utf-8") as f:
        prompt = f.read()
    cmd, kw = build_command(worker, prompt, project_dir=project_dir, node_dir=node_dir, model=model,
                            max_turns=max_turns, prompt_file=prompt_file, command_template=command_template,
                            extra_args=extra_args)
    run_env = {**os.environ, **(env or {}), "DREAMRSI_WORKER": worker, "DREAMRSI_NODE_DIR": node_dir}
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
