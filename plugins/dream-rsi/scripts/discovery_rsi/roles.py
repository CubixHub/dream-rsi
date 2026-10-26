"""Role prompt rendering and structured-output validation (paper Appendix A.1: Lead, Generation,
Evolution, Critique, Progress, Compiler).

Prompts are templates under ``prompts/role_<role>.md`` with ``$name`` placeholders (``string.
Template``), filled by the CLI from the harness's active role-prompt set (``harness.py``) and the
current DAG state. Agents write exactly one structured JSON file per invocation; :func:`validate_output`
checks it against the role's minimal schema before the CLI records it as a node/assessment/contribution.

Blinding (paper Section 3.1: "Blinded Critique"): :func:`blind_hypothesis` strips every field that
could leak authorship, harness, model, round, or lineage before a hypothesis is ever substituted
into a Critique prompt. Only Critique uses it; Progress is explicitly *ancestor-aware* and is given
full lineage on purpose.
"""
from __future__ import annotations

import json
import os
from string import Template

PROMPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")

ROLES = ("lead", "generation", "evolution", "critique", "progress", "compiler", "harness_editor")

# Fields a Critique prompt is allowed to see. Everything else (history_id, model, harness, round,
# cycle, parents, status, created_at, content_hash, id) is withheld from the rendered prompt text.
_BLIND_FIELDS = ("claim", "investigation_plan", "decision_criteria", "alternative_explanations", "evidence")

OUTPUT_SCHEMAS = {
    "lead": {"required": ["directions"], "list_fields": ["directions"]},
    "generation": {"required": ["claim", "investigation_plan", "decision_criteria"]},
    "evolution": {"required": ["claim", "investigation_plan", "decision_criteria"]},
    "critique": {"required": ["outcome"], "enum": {"outcome": ("a", "b", "tie", "insufficient_evidence")}},
    "progress": {"required": ["judgment"],
                 "enum": {"judgment": ("progress", "necessary_repair", "repetition", "insufficient_evidence")}},
    "compiler": {"required": ["population_or_system", "comparison", "required_outputs", "verification"]},
    "harness_editor": {"required": ["patches"], "list_fields": ["patches"]},
}


class RoleError(ValueError):
    pass


def blind_hypothesis(node: dict) -> dict:
    """Strip provenance/lineage fields before a hypothesis enters a Critique prompt."""
    return {k: node.get(k) for k in _BLIND_FIELDS}


def render(role: str, variables: dict, prompts_dir: str | None = None) -> str:
    if role not in ROLES:
        raise RoleError(f"unknown role {role!r}")
    path = os.path.join(prompts_dir or PROMPTS_DIR, f"role_{role}.md")
    with open(path, "r", encoding="utf-8") as f:
        tmpl = Template(f.read())
    safe = {k: ("" if v is None else v) for k, v in variables.items()}
    try:
        return tmpl.substitute(safe)
    except KeyError as e:
        raise RoleError(f"role {role} prompt missing variable {e}") from e


def render_rubric() -> str:
    with open(os.path.join(PROMPTS_DIR, "rubric.md"), "r", encoding="utf-8") as f:
        return f.read()


def validate_output(role: str, path: str) -> dict:
    """Load and minimally validate a role's structured JSON output file."""
    schema = OUTPUT_SCHEMAS.get(role)
    if schema is None:
        raise RoleError(f"unknown role {role!r}")
    if not os.path.isfile(path):
        raise RoleError(f"{role}: no output file at {path}")
    with open(path, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            raise RoleError(f"{role}: invalid JSON in {path}: {e}") from e
    if not isinstance(data, dict):
        raise RoleError(f"{role}: output must be a JSON object")
    for key in schema.get("required", []):
        if key not in data or data[key] in (None, ""):
            raise RoleError(f"{role}: output missing required field {key!r}")
    for key in schema.get("list_fields", []):
        if not isinstance(data.get(key), list):
            raise RoleError(f"{role}: field {key!r} must be a list")
    for key, allowed in schema.get("enum", {}).items():
        if data.get(key) not in allowed:
            raise RoleError(f"{role}: field {key!r}={data.get(key)!r} not in {allowed}")
    return data


def dag_summary(nodes: dict, max_chars: int = 2500) -> str:
    lines = []
    for n in sorted(nodes.values(), key=lambda x: x.created_at):
        lines.append(f"- {n.id} [{n.operation}, status={n.status}, parents={n.parents or 'none'}]: "
                     f"{n.claim[:160]}")
    text = "\n".join(lines) if lines else "(no hypotheses recorded yet)"
    return text[:max_chars]
