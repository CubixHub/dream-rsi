"""Continual-learning memory layer, third backend: Cognee (local knowledge graph + vector store).

No HTTP server — Cognee is driven as a **subprocess** of the cognee-mcp venv's Python interpreter
running the standalone ``cognee_runner.py`` (never imported; dream-rsi stays self-contained). Stdlib
only on this side, fail-open: every subprocess call has a hard timeout and any failure — timeout,
non-zero exit, malformed JSON, or Cognee's single-writer graph lock being held by a concurrent
ingest — degrades to "no recall this time" / "skip this write", never an exception into the loop.

**Single-writer gotcha** (verified against this machine's Cognee/Kuzu install): while an add+cognify
ingest is running, every concurrent search raises an ``IO exception: Could not set lock on file ...``.
So writes run **detached** (own log, own lock file under ``.dream-rsi/``), default only at
``end_of_run`` (never ``per_iteration`` by default — that would lock the graph while the next
iteration's discovery agents are trying to recall), and a second ingest while one is running is
skipped with a warning rather than queued or raced.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field

from .memory import _slug, DISABLE_ENV, _effective
from .state import now_iso
from .tree import read_json, atomic_write_json

HOME = os.path.expanduser("~")
DEFAULT_VENV_PY = os.path.join(HOME, "memory-stack/cognee/cognee-mcp/.venv/bin/python")
DEFAULT_ENV_FILE = os.path.join(HOME, ".config/memory-stack/cognee.env")
DEFAULT_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cognee_runner.py")
WRITE_MODES = ("end_of_run", "per_iteration", "off")
DEFAULT_CHUNK_SIZE = 800     # tokens; must match cognee_runner.py's own default
MAX_HIT_CHARS = 1500         # defense in depth: cognee_runner.py already caps hits this size, but a
                             # legacy chunk ingested before chunk_size was passed explicitly (or a
                             # future/older runner) could still return something oversized.


def _refuse_dataset(dataset: str) -> str | None:
    if dataset == "dev":
        return "dataset 'dev' is retired"
    if dataset.startswith("restricted"):
        return "dataset belongs to another project (restricted)"
    return None


@dataclass
class CogneeConfig:
    run_root: str
    project_dir: str
    task_name: str
    venv_py: str = DEFAULT_VENV_PY
    env_file: str = DEFAULT_ENV_FILE
    runner_script: str = DEFAULT_RUNNER
    dataset: str = ""
    recall_datasets: list = field(default_factory=list)
    write_mode: str = "end_of_run"
    enabled_pref: object = "auto"
    top_k: int = 5
    timeout_sec: float = 20.0
    chunk_size: int = DEFAULT_CHUNK_SIZE

    @classmethod
    def load(cls, task) -> "CogneeConfig":
        m = dict((task.data.get("memory") or {}).get("cognee") or {})
        if os.environ.get(DISABLE_ENV) == "1":
            m = {**m, "enabled": False, "write": "off"}
        default_dataset = _slug(os.path.basename(task.project_dir.rstrip("/")) or "project")
        dataset = m.get("dataset") or default_dataset
        recall_datasets = m.get("recall_datasets") or [dataset]
        write_mode = m.get("write", "end_of_run")
        if write_mode not in WRITE_MODES:
            write_mode = "end_of_run"
        return cls(
            run_root=task.root, project_dir=task.project_dir, task_name=task["name"],
            # explicit per-task config wins over the env var, which wins over the plugin default —
            # same precedence as memory.py's base_url resolution (config > env > default), so a
            # test/task that explicitly pins venv_py is never overridden by an ambient env var.
            venv_py=m.get("venv_py") or os.environ.get("DREAMRSI_COGNEE_VENV_PY") or DEFAULT_VENV_PY,
            env_file=m.get("env_file") or os.environ.get("DREAMRSI_COGNEE_ENV_FILE") or DEFAULT_ENV_FILE,
            runner_script=m.get("runner_script") or os.environ.get("DREAMRSI_COGNEE_RUNNER") or DEFAULT_RUNNER,
            dataset=dataset, recall_datasets=list(recall_datasets), write_mode=write_mode,
            enabled_pref=m.get("enabled", "auto"), top_k=int(m.get("top_k", 5)),
            timeout_sec=float(m.get("timeout_sec", 20.0)),
            chunk_size=int(m.get("chunk_size", DEFAULT_CHUNK_SIZE)),
        )

    def available(self) -> bool:
        return os.path.isfile(self.venv_py) and os.path.isfile(self.runner_script)

    def enabled(self) -> bool:
        return _effective(self.enabled_pref, self.available)


# ---------------------------------------------------------------------------- recall (search)
def search_chunks(cfg: CogneeConfig, query: str, warn=None) -> list[dict]:
    if not cfg.available():
        return []
    cmd = [cfg.venv_py, cfg.runner_script, "search", "--query", query,
          "--datasets", ",".join(cfg.recall_datasets), "--top-k", str(cfg.top_k), "--env-file", cfg.env_file]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=cfg.timeout_sec)
    except subprocess.TimeoutExpired:
        if warn:
            warn(f"memory: cognee search timed out after {cfg.timeout_sec}s")
        return []
    except OSError as e:
        if warn:
            warn(f"memory: cognee search failed to start: {type(e).__name__}: {e}")
        return []
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except (json.JSONDecodeError, IndexError):
        if warn:
            warn("memory: cognee search returned malformed output")
        return []
    if not data.get("ok"):
        if warn:
            if data.get("locked"):
                warn("memory: cognee graph is locked by a concurrent ingest; skipping recall")
            else:
                warn(f"memory: cognee search error: {data.get('error', 'unknown')}")
        return []
    results = data.get("results") or []
    for r in results:
        if isinstance(r, dict) and isinstance(r.get("text"), str) and len(r["text"]) > MAX_HIT_CHARS:
            r["text"] = r["text"][:MAX_HIT_CHARS]
    return results


def render_cognee_section(cfg: CogneeConfig, query: str, warn=None) -> str:
    """``### Source passages (Cognee)`` sub-section for ``memory.render_recall_section``."""
    if not cfg.enabled():
        return ""
    hits = search_chunks(cfg, query, warn)
    if not hits:
        return ""
    lines = ["### Source passages (Cognee)"]
    for h in hits:
        text = " ".join(str(h.get("text", "")).split())[:220]
        ds = h.get("dataset") or ""
        lines.append(f"- ({ds}) {text}" if ds else f"- {text}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- write (detached add+cognify)
def ingest_lock_path(run_root: str) -> str:
    return os.path.join(run_root, "cognee_ingest.lock")


def lock_status(run_root: str) -> dict:
    """Is an ingest currently running (pid-liveness checked; a dead pid's stale lock is cleared)."""
    path = ingest_lock_path(run_root)
    lock = read_json(path)
    if not lock:
        return {"locked": False}
    pid = lock.get("pid")
    try:
        os.kill(int(pid), 0)
        alive = True
    except (OSError, TypeError, ValueError):
        alive = False
    if not alive:
        try:
            os.unlink(path)
        except OSError:
            pass
        return {"locked": False}
    return {"locked": True, "pid": pid, "started_at": lock.get("started_at"), "dataset": lock.get("dataset")}


def build_ingest_materials(task, scope: str = "end_of_run", iteration: int | None = None) -> list[tuple[str, str]]:
    """Durable artifacts only — iteration summaries, winning proposals, harvested lessons rendered
    as text — never the whole node trees. Returns ``[(filename, text), ...]``."""
    # lazy: memory_record imports this module at its own top level, so this stays function-local
    from .memory_record import build_run_page, _harvest_lessons_tagged
    if scope != "per_iteration" or iteration is None:
        title, body = build_run_page(task)
        return [("dream-rsi-run-summary.md", f"# {title}\n\n{body}")]
    wd = task.iteration_dir(iteration)
    manifest = read_json(os.path.join(wd, "live_cycle_manifest.json")) or {}
    lines = [f"# Dream-RSI iteration {iteration} — {task['name']}", "",
             "```json", json.dumps(manifest, indent=2, default=str, sort_keys=True), "```", ""]
    attempts = os.path.join(wd, "attempts")
    if os.path.isdir(attempts):
        for cell in sorted(os.listdir(attempts)):
            prop = os.path.join(attempts, cell, "proposal.md")
            if os.path.isfile(prop):
                with open(prop, "r", encoding="utf-8") as f:
                    text = f.read()
                lines += [f"## Attempt {cell}", "", " ".join(text.split())[:1000], ""]
        for l in _harvest_lessons_tagged(attempts):   # harness-tagged (contribution record, 1.5.0)
            lines.append(f"- [{l.get('harness', 'claude')}/{l['kind']}] {l['lesson']} "
                         f"(applies when: {l['applies_when']})")
    return [(f"dream-rsi-iter-{iteration:04d}-summary.md", "\n".join(lines))]


def start_detached_ingest(task, cfg: CogneeConfig, scope: str = "end_of_run", iteration: int | None = None,
                          warn=None, dry_run: bool = False) -> dict:
    reason = _refuse_dataset(cfg.dataset)
    if reason:
        if warn:
            warn(f"memory: cognee ingest refused: {reason}")
        return {"skipped": True, "reason": reason}
    materials = build_ingest_materials(task, scope, iteration)
    if dry_run:
        return {"dry_run": True, "materials": [m[0] for m in materials], "dataset": cfg.dataset}
    if cfg.write_mode == "off":
        return {"skipped": True, "reason": "memory.cognee.write=off"}
    if not cfg.available():
        if warn:
            warn("memory: cognee venv/runner not found; skipping ingest")
        return {"skipped": True, "reason": "venv/runner not found"}
    st = lock_status(cfg.run_root)
    if st["locked"]:
        if warn:
            warn("memory: cognee ingest already running; skipping")
        return {"skipped": True, "reason": "already running", "pid": st.get("pid")}
    stamp = now_iso().replace(":", "").replace("-", "")
    ingest_dir = os.path.join(cfg.run_root, "cognee_ingest", stamp)
    materials_dir = os.path.join(ingest_dir, "materials")
    os.makedirs(materials_dir, exist_ok=True)
    paths = []
    for name, text in materials:
        p = os.path.join(materials_dir, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        paths.append(p)
    lock_path = ingest_lock_path(cfg.run_root)
    # Should-fix (independent review, 2026-10-26): the earlier lock_status() check above and the
    # write of the lock file used to happen on either side of the Popen call — a second call to
    # start_detached_ingest racing in between would also pass that check and spawn a second
    # ingest. O_CREAT|O_EXCL is atomic: at most one of two racing calls can create this file, so
    # at most one can proceed past this point. The pid goes in after the spawn succeeds (it isn't
    # known before); the placeholder before that is still enough to win/lose the race correctly.
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        if warn:
            warn("memory: cognee ingest already running; skipping")
        return {"skipped": True, "reason": "already running"}
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        # placeholder pid = *this* process (definitely alive right now) so a lock_status() call
        # landing in the narrow window before the real child pid is known below still reports
        # "locked" rather than finding an unresolvable/dead pid and deleting the lock early.
        json.dump({"pid": os.getpid(), "started_at": now_iso(), "dataset": cfg.dataset}, f)
    log_path = os.path.join(ingest_dir, "ingest.log")
    logf = open(log_path, "a", encoding="utf-8")
    cmd = [cfg.venv_py, cfg.runner_script, "add-cognify", "--dataset", cfg.dataset,
          "--lock-file", lock_path, "--chunk-size", str(cfg.chunk_size), "--env-file", cfg.env_file, *paths]
    try:
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        if warn:
            warn(f"memory: cognee ingest failed to start: {type(e).__name__}: {e}")
        try:
            os.unlink(lock_path)   # release: nothing is running, don't block the next attempt
        except OSError:
            pass
        return {"skipped": True, "reason": f"spawn failed: {e}"}
    finally:
        logf.close()   # the child inherited its own copy of the fd (Nit 5, independent review)
    atomic_write_json(lock_path, {"pid": proc.pid, "started_at": now_iso(), "dataset": cfg.dataset})
    return {"started": True, "pid": proc.pid, "log": log_path, "materials": [m[0] for m in materials]}
