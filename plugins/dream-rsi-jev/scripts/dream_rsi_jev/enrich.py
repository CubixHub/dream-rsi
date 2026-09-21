"""Feature 1 (failure triage) and the recording half of feature 2 (novelty/mechanism) and 6 (speculative).

Enricher contract (dream_rsi.ext): ``enrich(task, node_dir, verdict, ctx) -> {"metrics": {...}, "tags": [...], "fail_class"?}``.
Everything returned is stored on the node's ``eval/score.json`` and therefore on the recorded node.
"""
from __future__ import annotations

import os

from dream_rsi.tree import read_json, atomic_write_json
from .client import get_client, noul, choice, clip_text, JevError
from .config import jev_config, feature, enabled
from .context import read, is_cell_dir

FAIL_CHOICES = {
    "compile": "the artifact could not be built/parsed/imported at all (syntax, import, type or link error)",
    "runtime": "the artifact ran but crashed or raised during execution",
    "invalid": "the artifact ran to completion but its output violates the task contract (wrong shape, constraint, format)",
    "timeout": "the artifact ran too long and was killed",
    "env": "the failure is caused by the environment or missing dependency, not by the candidate itself",
}


def _jev_files(node_dir: str) -> dict:
    return {
        "novelty": os.path.join(node_dir, "eval", "jev_novelty.json"),
        "screen": os.path.join(node_dir, "eval", "jev_screen.json"),
    }


def failure_triage(task, node_dir: str, verdict: dict, ctx: dict) -> dict | None:
    if not enabled(task, "failure_triage"):
        return None
    if verdict.get("fail_class") in ("ok", "no_artifact", "screened", "duplicate") or verdict.get("score") is not None:
        return None
    err = verdict.get("error") or ""
    stderr = ctx.get("stderr") or ""
    if not (err.strip() or stderr.strip()):
        return None
    f = feature(task, "failure_triage")
    client = get_client(task, jev_config(task))
    state = {"evaluator_fail_class": verdict.get("fail_class"), "error": clip_text(err, 2000),
             "stderr_tail": clip_text(stderr, 1500), "task_contract": clip_text(read(task.path(task["problem_file"])), 1200)}
    answers = client.ask(state, {
        "fail_class": choice("Which kind of failure does `error` (with `stderr_tail`) describe?", FAIL_CHOICES),
        "repairable": noul("Could a careful edit of the candidate artifact itself fix this failure, without changing the environment or the task?"),
    }, feature="failure_triage")
    fc = answers["fail_class"]
    rep = answers["repairable"]["noul"]
    out = {"metrics": {"jev": {**(verdict.get("metrics", {}).get("jev") or {}),
                               "failure": {"fail_class": fc["choice"], "confidence": fc.get("confidence"),
                                           "probabilities": fc.get("probabilities"), "repairable_p": rep,
                                           "harness_fail_class": verdict.get("fail_class"),   # provenance (iter2 b02a01)
                                           "model": client.model}}},
           "tags": [f"jev:repairable" if rep >= 0.5 else "jev:hard"]}
    if f.get("override_fail_class", True) and (fc.get("confidence") or 0) >= float(f.get("min_confidence", 0.6)):
        out["fail_class"] = fc["choice"]
    return out


def enrich(task, node_dir: str, verdict: dict, ctx: dict) -> dict | None:
    """Merge the screener's recorded judgments (novelty, speculative) and add failure triage."""
    if not jev_config(task).get("enabled", True) or not is_cell_dir(node_dir):
        return None
    metrics_jev = dict((verdict.get("metrics") or {}).get("jev") or {})
    tags = []
    files = _jev_files(node_dir)
    nov = read_json(files["novelty"])
    if nov:
        metrics_jev["novelty_p"] = nov.get("novelty_p")
        metrics_jev["mechanism"] = nov.get("mechanism")
        metrics_jev["mechanism_confidence"] = nov.get("mechanism_confidence")
        if nov.get("mechanism"):
            tags.append(f"mechanism:{nov['mechanism']}")
        if nov.get("duplicate"):
            tags.append("jev:duplicate")
    scr = read_json(files["screen"])
    if scr:
        metrics_jev["p_beats_parent"] = scr.get("p_beats_parent")
        metrics_jev["screen_confidence"] = scr.get("confidence")
        if scr.get("screened_out"):
            tags.append("jev:screened")
    out = {"metrics": {"jev": metrics_jev} if metrics_jev else {}, "tags": tags}
    try:
        tri = failure_triage(task, node_dir, verdict, ctx)
    except JevError as e:
        tri = {"metrics": {"jev": {**metrics_jev, "failure_error": str(e)}}, "tags": []}
    if tri:
        out["metrics"]["jev"] = {**out["metrics"].get("jev", {}), **tri["metrics"]["jev"]}
        out["tags"] += tri.get("tags", [])
        if tri.get("fail_class"):
            out["fail_class"] = tri["fail_class"]
    return out
