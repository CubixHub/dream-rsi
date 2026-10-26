"""Investigation-package compilation (paper Section 3.2, Appendix A.3).

The paper compiles a selected computational plan into a "Harbor task" (Harbor is the authors'
internal task-execution substrate, not released). We generalize that to a documented, portable
JSON task spec with the same commitments the paper requires compilation to preserve: concrete
inputs, environment, required outputs, and verification checks, while keeping the hypothesis's
population/system, comparison, discriminating outcomes, and decision criteria intact. Unavailable
data and physical experiments remain explicit, named dependencies rather than being silently
dropped (paper: "Unavailable data and physical experiments remain explicit dependencies").

The compiler is pluggable (``task.json: compiler.plugin`` = dotted ``module:callable`` taking a
hypothesis dict and returning a task-spec dict) so a project can target its own execution
substrate (a real Harbor-like sandbox, a notebook runner, a wet-lab request form, ...). The
built-in :func:`compile_builtin` produces the generic, substrate-agnostic JSON spec documented in
docs/DISCOVERY-RSI.md.
"""
from __future__ import annotations

import importlib

TASK_SPEC_VERSION = 1


class CompileError(ValueError):
    pass


def compile_builtin(node: dict) -> dict:
    """Generic JSON investigation-package task spec (TASK_SPEC_VERSION 1).

    Fields map 1:1 onto the paper's compilation commitments:
      population_or_system / comparison / discriminating_outcomes / decision_criteria  <- claim,
        investigation_plan, decision_criteria (preserved verbatim from the hypothesis).
      inputs / environment / required_outputs / verification  <- the executable contract.
      unavailable_dependencies  <- explicit, named gaps (unresolved data access, physical
        experiments, anything the investigation plan names but cannot bind yet).
    """
    plan = node.get("investigation_plan", "")
    unresolved = [line.strip("- ").strip() for line in plan.splitlines()
                  if "unavailable" in line.lower() or "pending" in line.lower() or "requires:" in line.lower()]
    return {
        "task_spec_version": TASK_SPEC_VERSION,
        "node_id": node["id"],
        "population_or_system": node.get("claim", ""),
        "comparison": plan,
        "discriminating_outcomes": node.get("decision_criteria", {}),
        "alternative_explanations": node.get("alternative_explanations", []),
        "inputs": {"evidence": node.get("evidence", [])},
        "environment": {"runtime": "generalized-harbor-task", "notes": "substrate-agnostic; bind a real executor via task.json compiler.plugin"},
        "required_outputs": ["analysis_result", "comparison_table", "interpretation_note"],
        "verification": [
            "outputs match the declared comparison and population/system",
            "decision-criteria (support/weaken/unclear) are each addressed by at least one output",
            "alternative explanations are each either ruled out, bounded, or left as a named limitation",
        ],
        "unavailable_dependencies": unresolved,
    }


def _load_plugin(dotted: str):
    mod_name, _, fn_name = dotted.partition(":")
    if not fn_name:
        raise CompileError(f"compiler.plugin must be 'module:callable', got {dotted!r}")
    mod = importlib.import_module(mod_name)
    fn = getattr(mod, fn_name, None)
    if fn is None or not callable(fn):
        raise CompileError(f"compiler.plugin {dotted!r}: {fn_name} not found or not callable")
    return fn


def compile_investigation(node: dict, cfg: dict) -> dict:
    plugin = (cfg or {}).get("plugin")
    if plugin:
        fn = _load_plugin(plugin)
        spec = fn(node)
        if not isinstance(spec, dict):
            raise CompileError(f"compiler.plugin {plugin!r} did not return a dict")
        return spec
    return compile_builtin(node)
