#!/usr/bin/env python3
"""Evaluator template. Usage: evaluate.py <node_dir>.

Contract: write <node_dir>/eval/score.json (or print one JSON line) with
  {"score": <number|null>, "valid": <bool>, "fail_class": "ok|compile|runtime|timeout|invalid|env",
   "error": <string|null>, "metrics": {...}}
`score` is the raw task metric; task.json's score_direction/score_scale make it canonical.
"""
import json, os, sys

def main():
    node_dir = sys.argv[1]
    artifact = os.path.join(node_dir, "solution.py")   # must match task.json eval_program
    out = {"score": None, "valid": False, "fail_class": "invalid", "error": "TODO: implement evaluator", "metrics": {}}
    # ... run/measure the artifact here ...
    os.makedirs(os.path.join(node_dir, "eval"), exist_ok=True)
    with open(os.path.join(node_dir, "eval", "score.json"), "w") as f:
        json.dump(out, f)
    print(json.dumps(out))

if __name__ == "__main__":
    main()
