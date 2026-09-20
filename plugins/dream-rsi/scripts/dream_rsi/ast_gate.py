"""Static allowlist for model-written policy modules (SPEC S6, DESIGN D6).

The gate is a first line of defence; the sandboxed subprocess is the second. A module
that fails the gate is disqualified (never executed).
"""
from __future__ import annotations

import ast

ALLOWED_MODULES = {
    "math", "statistics", "collections", "itertools", "functools", "heapq", "bisect",
    "dataclasses", "typing", "enum", "operator", "fractions", "decimal", "abc", "numbers",
    "dream_rsi.policy_api", "dream_rsi.observation_signal",
}
FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "input",
    "breakpoint", "exit", "quit", "memoryview", "setattr", "delattr",
}
FORBIDDEN_ATTRS = {"__subclasses__", "__globals__", "__code__", "__builtins__", "__dict__",
                   "__class__", "__bases__", "__mro__", "__loader__", "__spec__", "gi_frame",
                   "f_back", "f_globals", "tb_frame"}
REQUIRED_CLASS = "OptimalPolicy"


class GateError(ValueError):
    pass


def check_policy_source(source: str) -> list[str]:
    """Return a list of violations (empty == passes)."""
    problems: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return [f"syntax error: {e}"]

    class_names = set()
    name_assign = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name not in ALLOWED_MODULES:
                    problems.append(f"import of {a.name!r} not allowed")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level:
                problems.append("relative imports not allowed")
            elif mod not in ALLOWED_MODULES:
                problems.append(f"import from {mod!r} not allowed")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                problems.append(f"use of {node.id!r} not allowed")
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTRS:
                problems.append(f"attribute {node.attr!r} not allowed")
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id == "getattr" and len(node.args) >= 2:
                a1 = node.args[1]
                if isinstance(a1, ast.Constant) and isinstance(a1.value, str) and a1.value.startswith("__"):
                    problems.append("getattr with dunder name not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            pass
        elif isinstance(node, ast.ClassDef):
            class_names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "NAME" and isinstance(node.value, ast.Constant):
                    name_assign = node.value.value
        if isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            problems.append("async constructs not allowed")

    target = name_assign or REQUIRED_CLASS
    if target not in class_names:
        problems.append(f"module must define class {target}")
    return sorted(set(problems))


def assert_policy_source(source: str) -> None:
    p = check_policy_source(source)
    if p:
        raise GateError("; ".join(p))
