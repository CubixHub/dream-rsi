"""Cognee writes (end-of-run ingest) for discovery_rsi. Recall (search/render) is reused verbatim
from ``dream_rsi.memory_cognee`` -- see ``memory.py``'s ``render_recall_section``, which calls
``dream_rsi.memory_cognee.render_cognee_section``/``CogneeConfig`` directly, no wrapper needed.

The write side differs only in *what gets ingested*: ``dream_rsi.memory_cognee.start_detached_
ingest`` hardcodes ``build_ingest_materials`` to dream-rsi's own run shape (iteration/dreams
dirs), so this module reuses dream_rsi's config dataclass and subprocess/lock plumbing
(``CogneeConfig``, ``lock_status``, ``ingest_lock_path``, the dataset-refusal check) but supplies
DiscoveryRSI's own materials: accepted hypotheses, the credit ledger summary, and harness-replay
decisions -- durable, already-synthesized artifacts, never raw role prompts/outputs or full
per-cell agent transcripts (paper-adjacent "never raw transcripts" instruction)."""
from __future__ import annotations

import json
import os
import subprocess

from dream_rsi.memory_cognee import CogneeConfig, _refuse_dataset, ingest_lock_path, lock_status
from dream_rsi.state import now_iso
from dream_rsi.tree import atomic_write_json, read_json

from .records import RecordStore
from . import credit as C


def build_ingest_materials(task) -> list[tuple[str, str]]:
    """Durable artifacts only. Returns ``[(filename, text), ...]``."""
    store = RecordStore(task)
    nodes = store.nodes()
    try:
        ledger = C.compute_ledger(store, task["credit"])
    except Exception:  # noqa: BLE001 -- never let a malformed ledger block an ingest
        ledger = None
    weights = ledger.hypothesis_weights if ledger else {}
    accepted = [n for n in nodes.values()
               if n.status in ("compiled", "selected") and weights.get(n.id, 0.0) > 0]
    lines = [f"# DiscoveryRSI run: {task['name']}", "", "## Accepted hypotheses"]
    for n in sorted(accepted, key=lambda n: -weights.get(n.id, 0.0)):
        lines.append(f"- **{n.id}** (weight={weights.get(n.id, 0.0):.3f}, cli_harness="
                     f"{n.cli_harness or 'unknown'}): {n.claim}")
    if not accepted:
        lines.append("- (none yet)")
    lines += ["", "## Credit ledger summary"]
    if ledger:
        lines.append(f"- hypotheses rated: {len(ledger.hypothesis_weights)}; "
                     f"histories credited: {len(ledger.trajectory_weights)}; "
                     f"duplicates suppressed: {len(ledger.duplicates_suppressed)}")
    else:
        lines.append("- (credit ledger unavailable)")
    lineage = read_json(task.path("harness", "lineage.json")) or {}
    if lineage:
        lines += ["", "## Harness-replay decisions"]
        for v, meta in sorted(lineage.items()):
            lines.append(f"- {v}: parent={meta.get('parent')}, rationale={(meta.get('rationale') or '')[:200]}")
        hdir = task.harness_dir()
        if os.path.isdir(hdir):
            for name in sorted(os.listdir(hdir)):
                if name.startswith("acceptance_v") and name.endswith(".json"):
                    verdict = read_json(os.path.join(hdir, name)) or {}
                    lines.append(f"- {name}: accepted={verdict.get('accepted')}, "
                                f"metric={verdict.get('primary_metric')}")
    return [("discoveryrsi-run-summary.md", "\n".join(lines))]


def start_detached_ingest(task, cfg: CogneeConfig, warn=None, dry_run: bool = False) -> dict:
    """Same protocol as ``dream_rsi.memory_cognee.start_detached_ingest`` (same lock file shape,
    same ``cognee_runner.py add-cognify`` subprocess contract, same dataset refusal), with
    DiscoveryRSI's own materials substituted in."""
    reason = _refuse_dataset(cfg.dataset)
    if reason:
        if warn:
            warn(f"memory: cognee ingest refused: {reason}")
        return {"skipped": True, "reason": reason}
    materials = build_ingest_materials(task)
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
    log_path = os.path.join(ingest_dir, "ingest.log")
    logf = open(log_path, "a", encoding="utf-8")
    cmd = [cfg.venv_py, cfg.runner_script, "add-cognify", "--dataset", cfg.dataset,
          "--lock-file", lock_path, "--chunk-size", str(cfg.chunk_size), "--env-file", cfg.env_file, *paths]
    try:
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        if warn:
            warn(f"memory: cognee ingest failed to start: {type(e).__name__}: {e}")
        return {"skipped": True, "reason": f"spawn failed: {e}"}
    atomic_write_json(lock_path, {"pid": proc.pid, "started_at": now_iso(), "dataset": cfg.dataset})
    return {"started": True, "pid": proc.pid, "log": log_path, "materials": [m[0] for m in materials]}


def maybe_ingest_end_of_run(task, warn=None) -> dict:
    """Called once from ``state.py`` when a run reaches ``done``. No-op unless Cognee is enabled
    and ``write_mode`` (default ``end_of_run``) actually calls for it here."""
    cfg = CogneeConfig.load(task)
    if not cfg.enabled() or cfg.write_mode != "end_of_run":
        return {"skipped": True, "reason": "disabled or write_mode != end_of_run"}
    return start_detached_ingest(task, cfg, warn=warn)
