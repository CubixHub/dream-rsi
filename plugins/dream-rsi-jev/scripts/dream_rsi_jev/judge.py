"""Feature 3: a rubric evaluator backed by Jev Score questions (composite scoring in code).

rubric.json (in the .dream-rsi dir):
{
  "artifact": "solution.md",                      # defaults to task.eval_program
  "state": {"problem": "problem.md"},             # extra files exposed to the judge (name -> path, relative to task root)
  "max_chars": 12000,
  "dimensions": [
    {"id": "correctness", "weight": 2, "instructions": "...", "levels": ["...", "...", "..."]},
    ...
  ],
  "gate": {"id": "on_topic", "instructions": "...", "min_p": 0.5}   # optional Noul gate: fails -> invalid
}
score = Σ weight·(score_i / (levels_i − 1)) / Σ weight  ∈ [0, 1]
"""
from __future__ import annotations

import json
import os
import sys

from dream_rsi.config import Task, find_run_dir
from dream_rsi.tree import read_json, atomic_write_json
from .client import get_client, score as score_q, noul, expected_unit, clip_text, JevError
from .config import jev_config, feature


def judge(task: Task, node_dir: str, rubric_path: str | None = None) -> dict:
    rubric_path = rubric_path or task.path(feature(task, "judge").get("rubric", "rubric.json"))
    rubric = read_json(rubric_path)
    if not rubric:
        raise JevError(f"rubric not found: {rubric_path}")
    artifact = os.path.join(node_dir, rubric.get("artifact") or task["eval_program"])
    out = {"score": None, "valid": False, "fail_class": "invalid", "error": None, "metrics": {}, "tags": []}
    if not os.path.isfile(artifact):
        out.update(fail_class="no_artifact", error=f"missing {os.path.basename(artifact)}")
        return _finish(node_dir, out)
    maxc = int(rubric.get("max_chars", 12000))
    with open(artifact, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if not text.strip():
        out.update(fail_class="invalid", error="empty artifact")
        return _finish(node_dir, out)
    state = {"artifact": clip_text(text, maxc)}
    for name, rel in (rubric.get("state") or {}).items():
        p = rel if os.path.isabs(rel) else task.path(rel)
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                state[name] = clip_text(f.read(), 6000)
        except OSError:
            state[name] = None
    questions = {}
    for d in rubric["dimensions"]:
        questions[d["id"]] = score_q(d["instructions"], d["levels"])
    gate = rubric.get("gate")
    if gate:
        questions["__gate__"] = noul(gate["instructions"])
    client = get_client(task, jev_config(task))
    answers = client.ask(state, questions, feature="judge")
    dims = {}
    total_w = acc = 0.0            # confidence-weighted (canonical score)
    total_w0 = acc0 = 0.0          # plain weighted mean (diagnostic)
    floor = float(feature(task, "judge").get("confidence_floor", 0.35))
    for d in rubric["dimensions"]:
        a = answers[d["id"]]
        u = expected_unit(a)
        w = float(d.get("weight", 1.0))
        conf = float(a.get("confidence") or 0.0)
        w_eff = w * (floor + (1.0 - floor) * conf)
        dims[d["id"]] = {"score": a.get("score"), "unit": u, "confidence": a.get("confidence"),
                         "probabilities": a.get("probabilities"), "weight": w, "effective_weight": round(w_eff, 4)}
        acc += w_eff * (u or 0.0); total_w += w_eff
        acc0 += w * (u or 0.0); total_w0 += w
    composite = acc / total_w if total_w else 0.0
    out["metrics"] = {"jev": {"judge": {"dimensions": dims, "model": client.model, "mock": client.is_mock,
                                        "confidence_floor": floor,
                                        "composite_unweighted": round(acc0 / total_w0, 6) if total_w0 else 0.0}}}
    if gate:
        gp = answers["__gate__"]["noul"]
        out["metrics"]["jev"]["judge"]["gate_p"] = gp
        if gp < float(gate.get("min_p", 0.5)):
            out.update(fail_class="invalid", error=f"gate '{gate['id']}' failed (p={gp:.2f})")
            return _finish(node_dir, out)
    out.update(score=round(composite, 6), valid=True, fail_class="ok")
    return _finish(node_dir, out)


def _finish(node_dir: str, out: dict) -> dict:
    os.makedirs(os.path.join(node_dir, "eval"), exist_ok=True)
    atomic_write_json(os.path.join(node_dir, "eval", "score.json"), out)
    print(json.dumps(out))
    return out


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="dreamrsi-jev-judge")
    p.add_argument("node_dir")
    p.add_argument("--rubric")
    p.add_argument("--root")
    a = p.parse_args(argv)
    root = a.root or os.environ.get("DREAMRSI_TASK_DIR") or find_run_dir(a.node_dir)
    if not root:
        print(json.dumps({"score": None, "valid": False, "fail_class": "env", "error": "no .dream-rsi task found"}))
        return 2
    task = Task.load(root)
    try:
        judge(task, os.path.abspath(a.node_dir), a.rubric)
        return 0
    except JevError as e:
        _finish(os.path.abspath(a.node_dir), {"score": None, "valid": False, "fail_class": "env", "error": f"jev: {e}", "metrics": {}})
        return 2


if __name__ == "__main__":
    sys.exit(main())
