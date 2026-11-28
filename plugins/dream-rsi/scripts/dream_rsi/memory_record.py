"""Continual-learning memory layer, "record" half: lesson harvesting from agent output dirs, posting
attempt/iteration/revision messages to the Honcho run session, distilling lessons into Honcho
conclusions (deduped), and syncing one LLM Wiki page per run. Stdlib only, no LLM calls, fail-open:
``MemoryContext.on_event`` never raises into the loop — any failure becomes one ``memory_warning``
line in ``log.jsonl`` and the caller's event logging continues unaffected.

Wired from ``cli.py``'s ``_logger`` so neither ``rollout.py`` nor ``dream.py`` need to know memory
exists; this module reacts to the same events already logged (``round_recorded``,
``revision_accepted``, ``iteration_frozen``, ``run_done``) by re-reading the run directory.
"""
from __future__ import annotations

import datetime
import difflib
import os
import re
import time

from .memory import HonchoMemory, LLMWikiMemory, MemoryConfig, resolve_wiki_project
from . import memory_cognee as MC
from .tree import read_json

LESSON_KINDS = ("procedural", "factual", "pitfall")
MAX_LESSONS_PER_FILE = 20
# Nit (independent review, 2026-10-26): bound how much _distill_conclusions can do per iteration —
# a slow-but-reachable Honcho issuing one query per candidate lesson must not be able to block
# `dreamrsi step` for an unbounded time; skip the rest with one warning instead.
MAX_LESSONS_DISTILLED = 20
MAX_DISTILL_SECONDS = 30.0


# ---------------------------------------------------------------------------- lesson harvesting
def harvest_lessons(node_or_version_dir: str, warn=None) -> list[dict]:
    """Read and validate ``lessons.json`` in an attempt or policy-version dir. Missing, unreadable,
    or malformed input is never fatal: bad entries are dropped individually, a fully bad file yields
    ``[]``. Never raises."""
    raw = read_json(os.path.join(node_or_version_dir, "lessons.json"))
    if raw is None:
        return []
    if not isinstance(raw, list):
        if warn:
            warn(f"memory: lessons.json in {node_or_version_dir} is not a list; ignoring")
        return []
    out = []
    for item in raw[:MAX_LESSONS_PER_FILE]:
        if not isinstance(item, dict):
            continue
        lesson = str(item.get("lesson") or "").strip()
        if not lesson:
            continue
        kind = item.get("kind")
        if kind not in LESSON_KINDS:
            kind = "factual"
        confidence = item.get("confidence")
        try:
            confidence = max(0.0, min(1.0, float(confidence))) if confidence is not None else None
        except (TypeError, ValueError):
            confidence = None
        out.append({
            "lesson": lesson[:600], "kind": kind,
            "applies_when": str(item.get("applies_when") or "").strip()[:300],
            "does_not_apply_when": str(item.get("does_not_apply_when") or "").strip()[:300],
            "evidence": str(item.get("evidence") or "").strip()[:300],
            "confidence": confidence,
        })
    return out


def _mechanism_excerpt(node_dir: str, chars: int = 280) -> str:
    try:
        with open(os.path.join(node_dir, "proposal.md"), "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    return " ".join(text.split())[:chars]


def _lesson_line(l: dict, task_name: str) -> str:
    scope = l.get("applies_when") or ""
    out = f"[{l['kind']}] {l['lesson']}"
    if scope:
        out += f" (applies when: {scope}"
        if l.get("does_not_apply_when"):
            out += f"; not when: {l['does_not_apply_when']}"
        out += ")"
    out += f" — task: {task_name}"
    return out


def _dedupe_new(candidates: list[str]) -> list[str]:
    """Drop near-identical strings within one batch (keep first occurrence)."""
    kept: list[str] = []
    for c in candidates:
        if not any(difflib.SequenceMatcher(None, c.lower(), k.lower()).ratio() > 0.92 for k in kept):
            kept.append(c)
    return kept


def _is_known(hc: HonchoMemory, observer: str, observed: str, content: str) -> bool:
    existing = hc.query_conclusions(content[:300], observer=observer, observed=observed, top_k=3)
    return any(difflib.SequenceMatcher(None, content.lower(), str(e.get("content", "")).lower()).ratio() > 0.92
               for e in existing)


# ---------------------------------------------------------------------------- Honcho recording
class MemoryContext:
    """One instance per ``dreamrsi`` process (built by ``cli.py``'s ``_logger``). Dispatches the
    events the loop already logs into Honcho messages/conclusions and an LLM Wiki page sync."""

    def __init__(self, task):
        self.task = task
        self.cfg = MemoryConfig.load(task)
        self.hc = HonchoMemory(self.cfg)
        self.wc = LLMWikiMemory(self.cfg)
        self.ccfg = MC.CogneeConfig.load(task)

    def warn(self, msg: str) -> None:
        from .state import log_event
        log_event(self.task.log_file(), "memory_warning", message=msg)

    def on_event(self, event: str, **f) -> None:
        try:
            if event == "round_recorded":
                self._on_round_recorded(f)
            elif event == "revision_accepted":
                self._on_revision_accepted(f)
            elif event == "iteration_frozen":
                self._on_iteration_frozen(f)
            elif event == "run_done":
                self._on_run_done(f)
        except Exception as e:  # noqa: BLE001 — memory is never allowed to break the loop
            self.warn(f"memory: on_event({event}) failed: {type(e).__name__}: {e}")

    # ---- per-attempt / per-revision --------------------------------------------------------
    def _on_round_recorded(self, f: dict) -> None:
        if not self.cfg.honcho_recording_enabled(self.hc):
            return
        t = f.get("iteration")
        sid = self.cfg.session_id()
        for res in f.get("results") or []:
            cell = res.get("cell")
            harness = res.get("harness") or "claude"
            node_dir = os.path.join(self.task.iteration_dir(t), "attempts", cell)
            lessons = harvest_lessons(node_dir, self.warn)
            content = (f"[attempt {cell}] iter={t} round={f.get('round')} harness={harness} score={res.get('score')} "
                       f"fail_class={res.get('fail_class')} mechanism: {_mechanism_excerpt(node_dir)}")
            if lessons:
                content += " | lessons: " + "; ".join(l["lesson"] for l in lessons[:5])
            self.hc.add_message(sid, self.cfg.discovery_peer_for(harness), content,
                                {"event": "attempt", "iteration": t, "cell": cell, "harness": harness,
                                 "score": res.get("score"), "fail_class": res.get("fail_class"),
                                 "lesson_count": len(lessons)})

    def _on_revision_accepted(self, f: dict) -> None:
        if not self.cfg.honcho_recording_enabled(self.hc):
            return
        t = f.get("iteration")
        version = f.get("version") or ""
        m = int(version[1:]) if version.startswith("v") and version[1:].isdigit() else None
        if m is None:
            return
        from .dream import version_dir
        vdir = version_dir(self.task, t, m)
        harness = f.get("harness") or "claude"
        lessons = harvest_lessons(vdir, self.warn)
        content = (f"[policy revision {version}] iter={t} harness={harness} V={f.get('V')} "
                   f"disqualified={f.get('disqualified') or 'no'}")
        if lessons:
            content += " | lessons: " + "; ".join(l["lesson"] for l in lessons[:5])
        self.hc.add_message(self.cfg.session_id(), self.cfg.developer_peer_for(harness), content,
                            {"event": "revision", "iteration": t, "version": version, "harness": harness,
                             "V": f.get("V"), "lesson_count": len(lessons)})

    # ---- per-iteration summary + conclusions + wiki page -----------------------------------
    def _on_iteration_frozen(self, f: dict) -> None:
        t = f.get("iteration")
        manifest = f.get("manifest") or {}
        sid = self.cfg.session_id()
        if self.cfg.honcho_recording_enabled(self.hc):
            attempts = os.path.join(self.task.iteration_dir(t), "attempts")
            lessons = []
            if os.path.isdir(attempts):
                for cell in sorted(os.listdir(attempts)):
                    lessons += harvest_lessons(os.path.join(attempts, cell))
            summary = (f"[iteration {t} frozen] policy={manifest.get('policy_version')} "
                       f"probes={manifest.get('probes')} rounds={manifest.get('rounds')} "
                       f"best={manifest.get('best_score')} baseline={manifest.get('baseline_score')} "
                       f"stop={manifest.get('stop_reason')} lessons_harvested={len(lessons)}")
            self.hc.add_message(sid, self.cfg.orchestrator_peer, summary,
                                {"event": "iteration_summary", "iteration": t})
            self._distill_conclusions(lessons)
        self._sync_wiki_page()
        if self.ccfg.write_mode == "per_iteration":
            MC.start_detached_ingest(self.task, self.ccfg, scope="per_iteration", iteration=t, warn=self.warn)

    def _on_run_done(self, f: dict) -> None:
        if self.cfg.honcho_recording_enabled(self.hc):
            self.hc.add_message(self.cfg.session_id(), self.cfg.orchestrator_peer,
                                f"[run done] completed_iterations={f.get('completed_iterations')} cost={f.get('cost')}",
                                {"event": "run_done"})
        if self.ccfg.write_mode == "end_of_run":
            MC.start_detached_ingest(self.task, self.ccfg, scope="end_of_run", warn=self.warn)
        self._sync_wiki_page()

    def _distill_conclusions(self, lessons: list[dict]) -> int:
        if not lessons:
            return 0
        lines = _dedupe_new([_lesson_line(l, self.task["name"]) for l in lessons])
        if len(lines) > MAX_LESSONS_DISTILLED:
            self.warn(f"memory: {len(lines)} distilled lessons this iteration, capped at "
                     f"{MAX_LESSONS_DISTILLED}; the rest are skipped (still on disk, not lost)")
            lines = lines[:MAX_LESSONS_DISTILLED]
        to_create = []
        deadline = time.monotonic() + MAX_DISTILL_SECONDS
        for i, content in enumerate(lines):
            if time.monotonic() > deadline:
                self.warn(f"memory: distillation time budget ({MAX_DISTILL_SECONDS:g}s) exceeded "
                         f"after {i}/{len(lines)} lessons checked; skipping the rest this iteration")
                break
            if _is_known(self.hc, self.cfg.orchestrator_peer, self.cfg.user_peer, content):
                continue
            to_create.append({"content": content, "observer_id": self.cfg.orchestrator_peer,
                              "observed_id": self.cfg.user_peer, "session_id": self.cfg.session_id()})
        created = self.hc.create_conclusions(to_create)
        return len(created)

    # ---- LLM Wiki page ----------------------------------------------------------------------
    def _sync_wiki_page(self) -> None:
        if not self.cfg.write_pages or not self.cfg.wiki_enabled(self.wc):
            return
        proj = resolve_wiki_project(self.cfg.project_dir, self.cfg.wiki_project_cfg, self.wc)
        if not proj or not proj.get("registered"):
            return
        slug = f"dream-rsi-{_slug(self.task['name'])}"
        title, body = build_run_page(self.task)
        write_wiki_page(self.wc, proj["id"], proj["path"], slug, title, body, self.cfg)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-") or "x"


def _harvest_lessons_tagged(attempts_dir: str) -> list[dict]:
    """Harvest every cell's lessons.json under ``attempts_dir`` and tag each with that cell's
    recorded harness (contribution record, 1.5.0) by loading the iteration's ``tree.json``."""
    from .tree import DiscoveryTree
    from .rollout import tree_path
    it_dir = os.path.dirname(attempts_dir)
    tree = None
    try:
        tree = DiscoveryTree.load(tree_path(it_dir))
    except (OSError, ValueError):
        pass
    out = []
    for cell in sorted(os.listdir(attempts_dir)):
        node = tree.get(cell) if tree else None
        harness = node.harness if node else "claude"
        for l in harvest_lessons(os.path.join(attempts_dir, cell)):
            out.append({**l, "harness": harness})
    return out


# ---------------------------------------------------------------------------- wiki page content
def build_run_page(task) -> tuple[str, str]:
    from .rollout import list_frozen_worlds, manifest_path
    from . import workers as W
    dev_harness = W.resolve_developer_worker(task["agent"])
    title = f"Dream-RSI run: {task['name']}"
    lines = [f"# {title}", "", f"Run directory: `{task.root}`", ""]
    worlds = list_frozen_worlds(task)
    lines += ["## Iterations", "", "| iter | policy | probes | rounds | best | baseline | stop |",
              "|---|---|---|---|---|---|---|"]
    best_overall = None
    for wd in worlds:
        m = read_json(manifest_path(wd)) or {}
        lines.append(f"| {m.get('iteration')} | {m.get('policy_version')} | {m.get('probes')} | {m.get('rounds')} | "
                     f"{m.get('best_score')} | {m.get('baseline_score')} | {m.get('stop_reason')} |")
        b = read_json(os.path.join(wd, "best", "best.json"))
        if b and b.get("score") is not None and (best_overall is None or b["score"] > best_overall["score"]):
            best_overall = {**b, "world": os.path.basename(wd)}
    lines.append("")
    if best_overall:
        lines += ["## Best mechanism so far", "",
                  f"- cell `{best_overall['cell']}` ({best_overall['world']}): score {best_overall['score']} "
                  f"(raw {best_overall.get('raw_score')})", ""]
    lines += ["## Winning policy changes", ""]
    if os.path.isdir(task.dreams_dir()):
        for name in sorted(os.listdir(task.dreams_dir())):
            sel = read_json(os.path.join(task.dreams_dir(), name, "selection.json"))
            if sel:
                lines.append(f"- {name}: **{sel['winner']}** ({sel['metric']}={sel.get('value')}) — {sel['note']}")
    lines.append("")
    lessons: list[dict] = []
    if os.path.isdir(task.runs_dir()):
        for it in sorted(os.listdir(task.runs_dir())):
            attempts = os.path.join(task.runs_dir(), it, "attempts")
            if os.path.isdir(attempts):
                lessons += _harvest_lessons_tagged(attempts)
    if os.path.isdir(task.dreams_dir()):
        for it in sorted(os.listdir(task.dreams_dir())):
            itdir = os.path.join(task.dreams_dir(), it)
            if os.path.isdir(itdir):
                for v in sorted(os.listdir(itdir)):
                    vdir = os.path.join(itdir, v)
                    if os.path.isdir(vdir):
                        lessons += [{**l, "harness": dev_harness} for l in harvest_lessons(vdir)]
    pitfalls = [l for l in lessons if l["kind"] == "pitfall"]
    if pitfalls:
        lines += ["## Failure modes to avoid", ""]
        for l in _dedupe_new([p["lesson"] for p in pitfalls])[:20]:
            lines.append(f"- {l}")
        lines.append("")
    lines += ["## Lessons", "", "| harness | kind | lesson | applies when | does not apply when | confidence |",
              "|---|---|---|---|---|---|"]
    seen: list[str] = []
    for l in lessons:
        key = l["lesson"].lower()
        if any(difflib.SequenceMatcher(None, key, s).ratio() > 0.92 for s in seen):
            continue
        seen.append(key)
        lines.append(f"| {l.get('harness', 'claude')} | {l['kind']} | {l['lesson']} | {l['applies_when']} | "
                     f"{l['does_not_apply_when']} | {l['confidence'] if l['confidence'] is not None else ''} |")
    lines.append("")
    return title, "\n".join(lines)


# ---------------------------------------------------------------------------- wiki page I/O
_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def _read_frontmatter_field(path: str, key: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            head = f.read(4096)
    except OSError:
        return None
    m = _FRONTMATTER_RE.match(head)
    if not m:
        return None
    for line in m.group(1).splitlines():
        if line.startswith(f"{key}:"):
            return line.split(":", 1)[1].strip().strip("'\"")
    return None


def _yaml_scalar(v) -> str:
    s = str(v).replace('"', '\\"')
    return f'"{s}"'


def _render_frontmatter(fm: dict) -> str:
    lines = ["---"]
    for k, v in fm.items():
        if isinstance(v, list):
            lines.append(f"{k}:" if v else f"{k}: []")
            for item in v:
                lines.append(f"  - {_yaml_scalar(item)}")
        elif isinstance(v, dict):
            lines.append(f"{k}:" if v else f"{k}: {{}}")
            for ik, iv in v.items():
                lines.append(f"  {ik}: {_yaml_scalar(iv)}")
        else:
            lines.append(f"{k}: {_yaml_scalar(v)}")
    lines.append("---")
    return "\n".join(lines)


def write_wiki_page(wc: LLMWikiMemory, project_id: str, project_path: str, slug: str, title: str, body: str,
                    cfg) -> dict:
    """Write/update ``<project_path>/<pages_dir>/<slug>.md`` with YAML frontmatter, optionally insert
    an index link, then call ``pages/embed``. Never writes under ``raw/``. Fail-open: returns a status
    dict, never raises (I/O errors are caught by the caller, ``MemoryContext.on_event``)."""
    page_path = os.path.join(project_path, cfg.pages_dir, f"{slug}.md")
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    created = _read_frontmatter_field(page_path, "created") or now
    fm = {"type": "dream-rsi-run", "title": title, "tags": ["dream-rsi"], "related": [],
          "sources": [], "created": created, "updated": now, "status": "active"}
    fm.update(cfg.frontmatter_extra or {})
    os.makedirs(os.path.dirname(page_path), exist_ok=True)
    with open(page_path, "w", encoding="utf-8") as f:
        f.write(_render_frontmatter(fm) + "\n\n" + body)
    rel_page = os.path.relpath(page_path, project_path)
    if cfg.index_heading:
        _insert_index_link(os.path.join(project_path, "wiki", "index.md"), cfg.index_heading, slug, title)
    embed_rel = os.path.relpath(page_path, os.path.join(project_path, "wiki"))
    result = wc.embed_page(project_id, embed_rel)
    return {"path": page_path, "relative": rel_page, "embed": result}


def _insert_index_link(index_path: str, heading: str, slug: str, title: str) -> None:
    link_line = f"- [[{slug}]] — {title}"
    try:
        with open(index_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    heading_line = f"## {heading}"
    if any(f"[[{slug}]]" in l for l in lines):
        return   # idempotent: link already present somewhere under this heading (or elsewhere)
    try:
        idx = next(i for i, l in enumerate(lines) if l.strip() == heading_line)
        lines.insert(idx + 1, link_line)
    except StopIteration:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [heading_line, "", link_line]
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
