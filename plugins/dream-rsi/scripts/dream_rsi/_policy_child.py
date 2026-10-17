"""Sandboxed child: executes one policy request and prints one JSON line. See policy_runner.py."""
from __future__ import annotations

import json
import os
import sys
import traceback
import types

if os.environ.get("DREAMRSI_CHILD_NPROC"):
    import resource
    _n = int(os.environ["DREAMRSI_CHILD_NPROC"])
    resource.setrlimit(resource.RLIMIT_NPROC, (_n, _n))

sys.path.insert(0, os.environ.get("DREAMRSI_PKG", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from dream_rsi import policy_api, observation_signal  # noqa: E402
from dream_rsi.policy_api import GridPlan, GridPlanningContext, SimResult, legal_grid_plan  # noqa: E402
from dream_rsi.question import IllegalBatch, NeedExecution, PolicyNondeterministic, Question  # noqa: E402
from dream_rsi.tree import DiscoveryTree  # noqa: E402

SAFE_BUILTINS = {
    k: __builtins__[k] if isinstance(__builtins__, dict) else getattr(__builtins__, k)
    for k in (
        "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float", "frozenset",
        "int", "isinstance", "issubclass", "iter", "len", "list", "map", "max", "min", "next",
        "object", "pow", "print", "range", "repr", "reversed", "round", "set", "slice", "sorted",
        "str", "sum", "tuple", "zip", "hasattr", "getattr", "property", "staticmethod",
        "classmethod", "super", "type", "ValueError", "TypeError", "KeyError", "IndexError",
        "Exception", "RuntimeError", "AttributeError", "StopIteration", "ZeroDivisionError",
        "NotImplementedError", "AssertionError", "True", "False", "None", "callable", "id", "hash",
        "format", "chr", "ord", "bytes", "complex", "__build_class__", "__name__",
    )
    if (k in __builtins__ if isinstance(__builtins__, dict) else hasattr(__builtins__, k))
}
ALLOWED_IMPORT_ROOTS = {"math", "statistics", "collections", "itertools", "functools", "heapq",
                        "bisect", "dataclasses", "typing", "enum", "operator", "fractions",
                        "decimal", "abc", "numbers", "dream_rsi"}


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if level != 0 or root not in ALLOWED_IMPORT_ROOTS:
        raise ImportError(f"import of {name!r} is not allowed in a policy")
    if root == "dream_rsi" and name not in ("dream_rsi.policy_api", "dream_rsi.observation_signal", "dream_rsi"):
        raise ImportError(f"import of {name!r} is not allowed in a policy")
    return __import__(name, globals, locals, fromlist, level)


def load_policy(source: str):
    mod = types.ModuleType("policy")
    builtins = dict(SAFE_BUILTINS)
    builtins["__import__"] = _safe_import
    mod.__dict__["__builtins__"] = builtins
    mod.__dict__["__name__"] = "policy"
    code = compile(source, "policy.py", "exec")
    exec(code, mod.__dict__)
    name = mod.__dict__.get("NAME", "OptimalPolicy")
    cls = mod.__dict__.get(name)
    if cls is None or not isinstance(cls, type):
        raise RuntimeError(f"policy module does not define class {name}")
    return cls


def emit(obj):
    sys.stdout.write(json.dumps(obj, allow_nan=False) + "\n")
    sys.stdout.flush()


def main():
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        req = json.load(f)
    mode = req["mode"]
    config = dict(req.get("config") or {})
    try:
        cls = load_policy(req["policy_source"])
        policy = cls(config)
    except Exception as e:  # noqa: BLE001
        emit({"status": "disqualified", "reason": f"policy failed to load: {e!r}",
              "traceback": traceback.format_exc()[-1500:]})
        return

    if mode == "plan_grid":
        try:
            ctx = GridPlanningContext(**{**req["context"], "history": tuple(req["context"].get("history", ()))})
            plan = policy.plan_grid(ctx)
            ok, why = legal_grid_plan(plan, ctx)
            if not ok:
                emit({"status": "disqualified", "reason": f"plan_grid: {why}"})
                return
            emit({"status": "ok", "result": {"branch_count": int(plan.branch_count),
                                             "refine_count": int(plan.refine_count),
                                             "reason": str(plan.reason)}})
        except Exception as e:  # noqa: BLE001
            emit({"status": "disqualified", "reason": f"plan_grid raised {e!r}",
                  "traceback": traceback.format_exc()[-1500:]})
        return

    tree = DiscoveryTree.from_dict(req["tree"])
    q = Question(tree, mode, req["workers"], req["round_limit"], req.get("baseline_score"),
                 req.get("executed_batches"), req.get("directions"))
    view = q.view
    try:
        res = policy.solve(view, req.get("budget"))
        if not isinstance(res, SimResult):
            res = policy_api.finalize_result(q, SimResult(notes={"note": "solve returned non-SimResult"}))
        if q.mode == "replay" and q.all_revealed():
            q.stop_reason = "all_revealed"
        elif q.rounds_used >= q.round_limit:
            q.stop_reason = "max_rounds"
        else:
            q.stop_reason = q.stop_reason or "empty_batch"
        res = policy_api.finalize_result(q, res)
        try:
            legal_at_stop = len(q.legal_actions())
        except Exception:  # noqa: BLE001
            legal_at_stop = None
        emit({"status": "ok", "result": {**res.to_dict(), "revealed": q.revealed_ids(),
                                         "trail": q.trail(), "stop_reason": q.stop_reason,
                                         "legal_at_stop": legal_at_stop}})
    except NeedExecution as ne:
        emit({"status": "need_execution", "batch": ne.batch, "round": ne.round_index,
              "revealed": q.revealed_ids(), "rounds_used": q.rounds_used})
    except IllegalBatch as ib:
        emit({"status": "disqualified", "reason": f"illegal batch: {ib}", "revealed": q.revealed_ids(),
              "trail": q.trail()})
    except PolicyNondeterministic as pn:
        emit({"status": "error", "reason": f"policy nondeterministic: {pn}"})
    except RecursionError:
        emit({"status": "disqualified", "reason": "recursion limit"})
    except Exception as e:  # noqa: BLE001
        emit({"status": "disqualified", "reason": f"policy raised {e!r}",
              "traceback": traceback.format_exc()[-1500:], "revealed": q.revealed_ids(),
              "trail": q.trail()})


if __name__ == "__main__":
    sys.setrecursionlimit(2000)
    main()
