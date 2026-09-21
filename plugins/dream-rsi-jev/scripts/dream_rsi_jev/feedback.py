"""Feature 4: replay-trajectory diagnosis for the policy developer (between-round feedback only)."""
from __future__ import annotations

import glob
import os

from dream_rsi.tree import read_json
from .client import get_client, noul, JevError
from .config import jev_config, enabled, feature

DIAGNOSES = {
    "serial_batches": "Did the policy often open only one cell per round while several promising legal candidates were available (serial probing instead of batching)?",
    "premature_stop": "Did the policy stop while unrevealed promising candidates (unopened roots or improving frontiers) clearly remained?",
    "over_pruning": "Did the policy abandon a branch after a single weak or failed result that a deeper attempt later recovered or could have recovered?",
    "wasted_probes": "Did the policy keep refining a branch whose scores had plateaued or regressed for several rounds?",
    "starved_repairable": "Did a branch whose last result was a repairable failure with a good earlier score never get another attempt?",
}


def _trajectory_state(world_json: dict, tree: dict | None, W: int) -> dict:
    nodes = {n["id"]: n for n in (tree or {}).get("nodes", [])}
    rounds = []
    for r in world_json.get("trail", []):
        revealed = []
        for cid in r.get("revealed", []):
            n = nodes.get(cid, {})
            j = (n.get("metrics") or {}).get("jev") or {}
            # self-discovered (iter3 b02a00): failure_triage writes metrics.jev.failure.repairable_p
            revealed.append({"cell": cid, "score": n.get("score"), "fail_class": n.get("fail_class"),
                             "repairable_p": (j.get("failure") or {}).get("repairable_p", j.get("repairable_p"))})
        rounds.append({"round": r.get("round"), "batch_size": len(r.get("batch", [])), "batch": r.get("batch"),
                       "revealed": revealed, "best_after": r.get("best_after")})
    return {"workers_W": W, "world_size": world_json.get("world_size"), "world_best": world_json.get("world_best"),
            "stop_reason": world_json.get("stop_reason"), "revealed_total": world_json.get("revealed_n"),
            "rounds": rounds}


def feedback(task, t: int, m, result: dict, vdir: str) -> str | None:
    if not enabled(task, "diagnosis"):
        return None
    client = get_client(task, jev_config(task))
    rows = []
    for wj in sorted(glob.glob(os.path.join(vdir, "replay", "*.json"))):
        world = read_json(wj) or {}
        if world.get("status") != "ok":
            continue
        wname = os.path.basename(wj)[:-5]
        min_rounds = int(feature(task, "diagnosis").get("min_rounds", 2))
        n_rounds = len(world.get("trail", []))
        if n_rounds < min_rounds:
            rows.append((wname, {"skipped": f"{n_rounds} round(s) < min_rounds={min_rounds}: the diagnoses need a multi-round trajectory"}))
            continue
        tree = read_json(os.path.join(task.runs_dir(), wname, "tree.json"))
        state = _trajectory_state(world, tree, task.workers)
        try:
            ans = client.ask(state, {k: noul(v) for k, v in DIAGNOSES.items()}, feature="diagnosis")
        except JevError as e:
            rows.append((wname, {"error": str(e)}))
            continue
        rows.append((wname, {k: ans[k]["noul"] for k in DIAGNOSES}))
    if not rows:
        return None
    lines = ["## Jev diagnosis of this version's replay trajectories (System One judgments, p = probability the problem is present)", "",
             "| world | " + " | ".join(DIAGNOSES) + " |", "|---|" + "---|" * len(DIAGNOSES)]
    for wname, d in rows:
        if "error" in d:
            lines.append(f"| {wname} | (jev error: {d['error']}) |")
        elif "skipped" in d:
            lines.append(f"| {wname} | (skipped: {d['skipped']}) |")
        else:
            lines.append(f"| {wname} | " + " | ".join(f"{d[k]:.2f}" for k in DIAGNOSES) + " |")
    lines += ["", "Treat p ≥ 0.6 as a likely defect of the decision rule to fix in the next version; p ≤ 0.3 as absent.",
              f"(model: {client.model}{' — MOCK, not a real judgment' if client.is_mock else ''})"]
    return "\n".join(lines)
