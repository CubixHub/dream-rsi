"""Neutral extension points for variants (e.g. plugins/dream-rsi-jev). Empty by default.

``task.json``:
    "extensions": {
        "paths": ["/abs/path/to/variant/scripts"],       # added to sys.path before import
        "screeners": ["pkg.mod:func"],                    # (task, node_dir, ctx) -> verdict|None  (before the evaluator)
        "enrichers": ["pkg.mod:func"],                    # (task, node_dir, verdict, ctx) -> {"metrics":{}, "tags":[]}|None (after)
        "feedback": ["pkg.mod:func"],                     # (task, t, m, result, vdir) -> markdown|None (developer feedback)
        "candidate_screeners": ["pkg.mod:func"],          # (task, t, m, source) -> {"reject": bool, "notes": [..]}|None
        "cell_order": "pkg.mod:func"                      # (task, cells) -> cells (evaluation order)
    }
Every hook is fail-open: an exception is logged into the verdict/notes and the loop continues unchanged.
"""
from __future__ import annotations

import importlib
import os
import sys
import traceback


def _load(spec: str):
    mod, _, fn = spec.partition(":")
    if not mod or not fn:
        raise ValueError(f"bad hook spec {spec!r} (expected 'package.module:function')")
    return getattr(importlib.import_module(mod), fn)


def _prepare(task) -> dict:
    ext = task.data.get("extensions") or {}
    for p in ext.get("paths") or []:
        p = os.path.abspath(os.path.expanduser(p))
        if p not in sys.path:
            sys.path.insert(0, p)
    return ext


def hooks(task, kind: str) -> list:
    ext = _prepare(task)
    out = []
    for spec in ext.get(kind) or []:
        try:
            out.append((spec, _load(spec)))
        except Exception as e:  # noqa: BLE001
            out.append((spec, None))
            _warn(task, f"cannot load {kind} hook {spec}: {e}")
    return out


def single(task, kind: str):
    ext = _prepare(task)
    spec = ext.get(kind)
    if not spec:
        return None
    try:
        return _load(spec)
    except Exception as e:  # noqa: BLE001
        _warn(task, f"cannot load {kind} hook {spec}: {e}")
        return None


def call(task, kind: str, *args):
    """Call every hook of ``kind``; return list of (spec, result_or_None, error_or_None)."""
    results = []
    for spec, fn in hooks(task, kind):
        if fn is None:
            results.append((spec, None, "not loaded"))
            continue
        try:
            results.append((spec, fn(task, *args), None))
        except Exception as e:  # noqa: BLE001
            results.append((spec, None, f"{type(e).__name__}: {e}"))
            _warn(task, f"{kind} hook {spec} failed: {e}\n{traceback.format_exc()[-600:]}")
    return results


def _warn(task, msg: str) -> None:
    try:
        from .state import log_event
        log_event(task.log_file(), "extension_warning", message=msg)
    except Exception:  # noqa: BLE001
        pass
