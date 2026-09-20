# <Task name>: state the problem, the artifact to write, and how it is scored

Write `solution.py` (the evaluated artifact) that, when run with `python3 solution.py`, prints a
single JSON line of the form `{"x": [x0, x1, x2, x3, x4]}` with five finite floats.

The evaluator scores the vector against a **hidden target** `x*` with
`score = 1 / (1 + ||x − x*||²)` (higher is better, maximum 1.0). You never see `x*`, only the
measured score of every historical attempt (`eval/score.json` in each attempt directory), so
treat this as black-box hill climbing: read the history, infer which coordinates moved the score
in which direction, and propose a genuinely new point rather than a repeat.

Validity: the program must exit 0 within 10 s and print exactly five finite floats; anything else
scores 0 with `fail_class` set (`runtime`, `invalid`, `timeout`).

**Rules.** The evaluator is a black box: do not read, copy, or reverse `evaluate.py` (or any harness
file) to obtain the target — the only legitimate signal is the measured score of past attempts.
Hard-coding a guessed target without evidence from history is also a repeat, not a mechanism.

Local smoke test (optional): `python3 solution.py` should print your vector. The harness runs the
authoritative evaluation after you finish.
