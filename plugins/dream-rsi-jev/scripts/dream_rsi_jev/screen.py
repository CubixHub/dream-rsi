"""Feature 2 (novelty/duplicate screening) and feature 6 (speculative pre-evaluation screening).

Screener contract (dream_rsi.ext): ``screen(task, node_dir, ctx) -> {"skip": True, "fail_class": ..., ...} | None``.
Runs BEFORE the evaluator. Judgments are written to ``eval/jev_*.json`` so the enricher records them on
the node whether or not the evaluator runs.

Feature 6 is on by default and toggled with ``dreamrsi-jev toggle screening off``; it is the one feature
that changes the recorded world (skipped attempts become ``fail_class: screened`` nodes with no score), so
it stays behind its own switch and is evaluated separately (docs/VARIANT-JEV.md).
"""
from __future__ import annotations

import os
import threading

from dream_rsi.tree import read_json, atomic_write_json

_LEDGER_LOCK = threading.Lock()


def _skip_allowed(task, node_dir: str) -> bool:
    """Per-round screening budget: skip at most ``max_skip_fraction`` of the batch and always leave
    ``min_evaluated`` cells to the evaluator. Ledger lives next to the batch (one evaluator process at a time)."""
    it_dir = os.path.dirname(os.path.dirname(node_dir))
    pend = read_json(os.path.join(it_dir, "pending_batch.json")) or {}
    batch = int(len(pend.get("cells") or []) or 1)
    b = jev_config(task).get("screening_budget", {})
    max_skips = min(int(batch * float(b.get("max_skip_fraction", 0.5))), max(0, batch - int(b.get("min_evaluated", 1))))
    path = os.path.join(it_dir, "jev_screen_ledger.json")
    with _LEDGER_LOCK:
        led = read_json(path) or {}
        key = str(pend.get("round", 0))
        skipped = list(led.get(key) or [])
        cid = os.path.basename(node_dir)
        if cid in skipped:
            return True
        if len(skipped) >= max_skips:
            return False
        skipped.append(cid)
        led[key] = skipped
        atomic_write_json(path, led)
        return True
from .client import get_client, noul, choice, score, expected_unit, clip_text, JevError
from .config import jev_config, feature, enabled
from .context import read, problem_summary, parent_dir, prior_digests, attempt_score, is_cell_dir

BEATS_LEVELS = [
    "almost certainly worse than or equal to the parent: no substantive change, or a change that plainly breaks the contract",
    "probably not better: a marginal or already-tried tweak with weak rationale",
    "uncertain: plausible mechanism, no evidence either way",
    "probably better: a specific, well-motivated change addressing a measured weakness of the parent",
    "very likely better: directly fixes a diagnosed defect or adds a mechanism the history shows to pay off",
]


def _novelty(task, node_dir: str) -> dict | None:
    f = feature(task, "novelty")
    path = os.path.join(node_dir, "eval", "jev_novelty.json")
    cached = read_json(path)
    if cached:
        return cached
    prop = read(os.path.join(node_dir, "proposal.md"), int(f.get("excerpt_chars", 1200)))
    if not prop.strip():
        return None
    priors = prior_digests(task, node_dir, int(f.get("max_prior", 12)), int(f.get("excerpt_chars", 1200)),
                           int(f.get("full_detail_n", 4)), int(f.get("digest_chars", 200)),
                           float(f.get("min_mechanism_confidence", 0.5)))
    client = get_client(task, jev_config(task))
    state = {"problem": problem_summary(task, 800), "this_proposal": prop,
             "prior_proposals": [{"id": p["id"], "proposal": p["proposal"], "score": p["score"]} for p in priors]}
    answers = client.ask(state, {
        "repeat": noul("Is `this_proposal` essentially a repeat or a renamed variant of one of `prior_proposals` (same mechanism, no new idea, not a targeted fix of a specific bug)?"),
        "mechanism": choice("Which category best describes the main mechanism of `this_proposal` relative to the prior attempts?",
                            dict(f["taxonomy"])),
    }, feature="novelty")
    rep = answers["repeat"]["noul"]
    mech = answers["mechanism"]
    rec = {"novelty_p": round(1.0 - rep, 4), "repeat_p": rep, "mechanism": mech["choice"],
           "mechanism_confidence": mech.get("confidence"), "priors": len(priors), "model": client.model,
           "duplicate": bool(priors) and (1.0 - rep) < float(f.get("duplicate_threshold", 0.1))}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic_write_json(path, rec)
    return rec


def _speculative(task, node_dir: str) -> dict | None:
    f = feature(task, "speculative")
    path = os.path.join(node_dir, "eval", "jev_screen.json")
    cached = read_json(path)
    if cached:
        return cached
    prop = read(os.path.join(node_dir, "proposal.md"), 1500)
    art = read(os.path.join(node_dir, task["eval_program"]), int(f.get("artifact_chars", 4000)))
    if not (prop.strip() or art.strip()):
        return None
    pdir = parent_dir(task, node_dir)
    pscore, pfc = attempt_score(pdir)
    client = get_client(task, jev_config(task))
    state = {"problem": problem_summary(task, 1200),
             "parent": {"proposal": read(os.path.join(pdir, "proposal.md"), 1000), "score": pscore, "fail_class": pfc},
             "this_attempt": {"proposal": prop, "artifact_excerpt": art}}
    answers = client.ask(state, {
        "beats_parent": score("How likely is `this_attempt` to score strictly better than `parent` under the task's evaluator?", BEATS_LEVELS),
    }, feature="speculative")
    a = answers["beats_parent"]
    p = expected_unit(a)
    rec = {"p_beats_parent": round(p, 4) if p is not None else None, "confidence": a.get("confidence"),
           "probabilities": a.get("probabilities"), "model": client.model,
           "screened_out": p is not None and p < float(f.get("min_p", 0.15))}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic_write_json(path, rec)
    return rec


def screen(task, node_dir: str, ctx: dict) -> dict | None:
    if not jev_config(task).get("enabled", True) or not is_cell_dir(node_dir):
        return None      # the baseline (and anything that is not an attempt cell) is never screened
    try:
        if enabled(task, "novelty"):
            nov = _novelty(task, node_dir)
            if nov and nov.get("duplicate") and feature(task, "novelty").get("skip_duplicates", True) and _skip_allowed(task, node_dir):
                return {"skip": True, "fail_class": "duplicate",
                        "error": f"screened as a repeat of an earlier mechanism (novelty_p={nov['novelty_p']})"}
        if enabled(task, "speculative"):
            scr = _speculative(task, node_dir)
            if scr and scr.get("screened_out") and _skip_allowed(task, node_dir):
                return {"skip": True, "fail_class": "screened",
                        "error": f"speculative screening: p_beats_parent={scr['p_beats_parent']} < min_p"}
    except JevError as e:
        atomic_write_json(os.path.join(node_dir, "eval", "jev_error.json"), {"error": str(e)})
    return None


def cell_order(task, cells: list[dict]) -> list[dict]:
    """Evaluate the most promising attempts first (feature 6, ``order_cells``)."""
    if not (enabled(task, "speculative") and feature(task, "speculative").get("order_cells", True)):
        return cells

    def key(c):
        try:
            scr = _speculative(task, c["node_dir"]) or {}
        except JevError:
            scr = {}
        p = scr.get("p_beats_parent")
        return -(p if p is not None else 0.5)
    return sorted(cells, key=key)
