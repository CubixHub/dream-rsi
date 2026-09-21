"""Read attempt context (proposal, parent, siblings, problem) for the judgments. Prefix-safe: only
material that exists at evaluation time of this node is used, and results are recorded on the node."""
from __future__ import annotations

import glob
import os

from dream_rsi.tree import read_json, parse_cell, cell_id
from .client import clip_text


def read(path: str, n: int | None = None) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            s = f.read()
    except OSError:
        return ""
    return clip_text(s, n) if n else s


def problem_summary(task, n: int = 1500) -> str:
    return read(task.path(task["problem_file"]), n)


def attempt_score(node_dir: str):
    v = read_json(os.path.join(node_dir, "eval", "score.json")) or {}
    return v.get("score"), v.get("fail_class")


def is_cell_dir(node_dir: str) -> bool:
    try:
        parse_cell(os.path.basename(node_dir))
        return True
    except Exception:  # noqa: BLE001
        return False


def parent_dir(task, node_dir: str) -> str:
    cid = os.path.basename(node_dir)
    b, a = parse_cell(cid)
    if a == 0:
        return task.baseline_dir()
    return os.path.join(os.path.dirname(node_dir), cell_id(b, a - 1))


def prior_proposals(task, node_dir: str, max_prior: int, excerpt: int) -> list[dict]:
    """Baseline + earlier iterations + siblings that already have a proposal (excluding self)."""
    items = []
    base = task.baseline_dir()
    if os.path.isfile(os.path.join(base, "proposal.md")):
        s, fc = attempt_score(base)
        items.append({"id": "baseline", "proposal": read(os.path.join(base, "proposal.md"), excerpt), "score": s, "fail_class": fc})
    it_dir = os.path.dirname(os.path.dirname(node_dir))
    runs = os.path.dirname(it_dir)
    dirs = []
    for d in sorted(glob.glob(os.path.join(runs, "iter_*", "attempts", "b*a*"))):
        if os.path.abspath(d) == os.path.abspath(node_dir):
            continue
        if os.path.isfile(os.path.join(d, "proposal.md")):
            dirs.append(d)
    for d in dirs[-max_prior:]:
        s, fc = attempt_score(d)
        items.append({"id": os.path.relpath(d, runs), "proposal": read(os.path.join(d, "proposal.md"), excerpt),
                      "score": s, "fail_class": fc})
    return items


def prior_digests(task, node_dir: str, max_prior: int, excerpt: int, full_detail_n: int = 4,
                  digest_chars: int = 200, min_mechanism_confidence: float = 0.5) -> list[dict]:
    """Tiered priors (self-discovered, iter4 b01a00/b01a01): the most recent ``full_detail_n`` items keep their
    full excerpt; earlier ones collapse to a one-line digest tagged with their own cached mechanism judgment —
    only when that judgment was confident. Items keep the ``prior_proposals`` shape; a prior without a cached
    ``eval/jev_novelty.json`` keeps its full excerpt (fail-open)."""
    items = prior_proposals(task, node_dir, max_prior, excerpt)
    if int(full_detail_n) <= 0 or len(items) <= int(full_detail_n):
        return items
    runs = os.path.dirname(os.path.dirname(os.path.dirname(node_dir)))
    out = []
    for i, it in enumerate(items):
        if i >= len(items) - int(full_detail_n):
            out.append(it)
            continue
        d = task.baseline_dir() if it["id"] == "baseline" else os.path.join(runs, it["id"])
        nov = read_json(os.path.join(d, "eval", "jev_novelty.json")) or {}
        if not nov:
            out.append(it)
            continue
        mech, conf = nov.get("mechanism"), nov.get("mechanism_confidence")
        tag = f"[{mech}] " if mech and conf is not None and float(conf) >= float(min_mechanism_confidence) else ""
        flat = " ".join((it.get("proposal") or "").split())
        head = flat if len(flat) <= int(digest_chars) else flat[: int(digest_chars)].rstrip() + "…"
        out.append({**it, "proposal": f"{tag}score={it.get('score')} — {head}", "digest": True})
    return out
