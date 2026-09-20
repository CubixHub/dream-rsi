#!/usr/bin/env python3
"""Toy evaluator: score = 1/(1+||x - x*||^2). Usage: evaluate.py <node_dir>. Writes <node_dir>/eval/score.json."""
import json
import math
import os
import subprocess
import sys

TARGET = [3.0, -1.0, 2.0, 0.5, 4.0]


def main():
    node_dir = sys.argv[1]
    prog = os.path.join(node_dir, "solution.py")
    out = {"score": None, "valid": False, "fail_class": "invalid", "error": None, "metrics": {}}
    try:
        proc = subprocess.run([sys.executable, prog], capture_output=True, text=True, timeout=10, cwd=node_dir)
    except subprocess.TimeoutExpired:
        out.update(fail_class="timeout", error="solution.py exceeded 10s")
        return finish(node_dir, out)
    if proc.returncode != 0:
        out.update(fail_class="runtime", error=(proc.stderr or proc.stdout)[-800:])
        return finish(node_dir, out)
    vec = None
    for line in reversed(proc.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                vec = json.loads(line).get("x")
                break
            except json.JSONDecodeError:
                continue
    if not (isinstance(vec, list) and len(vec) == 5 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in vec)):
        out.update(fail_class="invalid", error=f"expected {{'x': [5 floats]}}, got: {proc.stdout[-300:]!r}")
        return finish(node_dir, out)
    d2 = sum((float(a) - b) ** 2 for a, b in zip(vec, TARGET))
    out.update(score=1.0 / (1.0 + d2), valid=True, fail_class="ok", metrics={"dist2": d2, "n_valid": 5, "n_total": 5})
    return finish(node_dir, out)


def finish(node_dir, out):
    os.makedirs(os.path.join(node_dir, "eval"), exist_ok=True)
    with open(os.path.join(node_dir, "eval", "score.json"), "w") as f:
        json.dump(out, f)
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
