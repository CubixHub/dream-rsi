"""Linked research records (paper Section 3.1, Appendix A.1-A.2).

Four append-only JSONL registries under ``.discovery-rsi/records/``:

* ``nodes.jsonl``         -- hypothesis versions (Definition 1: claim, investigation plan,
  decision criteria, alternative explanations), with parents and the producing operation.
* ``contributions.jsonl`` -- links a history (agent trajectory) to a hypothesis as a
  ``proposal``, ``supporting_investigation``, or ``coordination_decision`` (Appendix A.3).
* ``assessments.jsonl``   -- blinded pairwise Critique outcomes and ancestor-aware Progress
  judgments (Section 3.3, Appendix B.1).
* ``compiled.jsonl``      -- investigation packages produced by the Compiler (Section 3.2).

Records are immutable once written (append-only, content-hashed); a "revision" is a *new*
node whose ``parents`` names its predecessor. Ancestry is therefore a DAG by construction: a
node can only name parents that already exist in the store, so no cycle can form. A shared
artifact can inform several hypotheses without making them descendants of one another --
that is recorded as shared ``evidence`` references, not as a parent edge.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any

OPERATIONS = ("generate", "evolve", "repair", "crossover", "restart")
NODE_STATUSES = ("proposed", "critiqued", "progressed", "compiled", "selected", "rejected")
CONTRIBUTION_TYPES = ("proposal", "supporting_investigation", "coordination_decision")
ASSESSMENT_KINDS = ("pairwise_critique", "progress")
PAIRWISE_OUTCOMES = ("a", "b", "tie", "insufficient_evidence")
PROGRESS_JUDGMENTS = ("progress", "necessary_repair", "repetition", "insufficient_evidence")


class RecordError(ValueError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def content_hash(payload: dict) -> str:
    """Stable sha256 over a record's content, excluding its own hash field."""
    body = {k: v for k, v in payload.items() if k != "content_hash"}
    blob = json.dumps(body, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass
class HypothesisNode:
    id: str
    claim: str
    investigation_plan: str
    decision_criteria: dict          # {"support": str, "weaken": str, "unclear": str}
    alternative_explanations: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)       # source refs: paths/URLs/node ids
    parents: list[str] = field(default_factory=list)
    operation: str = "generate"
    history_id: str = ""             # agent trajectory that produced this version
    harness: str = "v000"            # role-prompt-set version in effect (paper psi, harness.py)
    cli_harness: str = ""            # the CLI harness that performed this call (agy/codex/claude/...);
                                      # a different concept from "harness" above -- see memory.py's docstring
    model: str = ""
    round: int = 0
    cycle: int = 0
    status: str = "proposed"
    created_at: str = ""
    content_hash: str = ""

    def __post_init__(self):
        if self.operation not in OPERATIONS:
            raise RecordError(f"node {self.id}: unknown operation {self.operation!r}")
        if self.status not in NODE_STATUSES:
            raise RecordError(f"node {self.id}: unknown status {self.status!r}")
        for k in ("support", "weaken", "unclear"):
            self.decision_criteria.setdefault(k, "")
        if not self.created_at:
            self.created_at = now_iso()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Contribution:
    id: str
    node_id: str
    history_id: str
    role: str                        # lead|generation|evolution|critique|progress|compiler
    contribution_type: str
    episode: str = ""
    prompt_file: str = ""            # artifact pointers for export_sft.py's "transcript" reference
    output_file: str = ""
    cli_harness: str = ""            # the CLI harness that performed this call (agy/codex/claude/...)
    created_at: str = ""
    content_hash: str = ""

    def __post_init__(self):
        if self.contribution_type not in CONTRIBUTION_TYPES:
            raise RecordError(f"contribution {self.id}: unknown type {self.contribution_type!r}")
        if not self.created_at:
            self.created_at = now_iso()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Assessment:
    id: str
    kind: str                        # pairwise_critique|progress
    history_id: str                  # the Critique/Progress trajectory that produced this
    subject_a: str                   # node id (progress: the revision; pairwise: hypothesis A)
    subject_b: str = ""              # pairwise: hypothesis B; empty for progress
    outcome: str = ""                # pairwise: a|b|tie|insufficient_evidence
    judgment: str = ""               # progress: progress|necessary_repair|repetition|insufficient_evidence
    rubric: dict = field(default_factory=dict)      # anchored-criteria scores (prompts/rubric.md)
    blinded: bool = True
    created_at: str = ""
    content_hash: str = ""

    def __post_init__(self):
        if self.kind not in ASSESSMENT_KINDS:
            raise RecordError(f"assessment {self.id}: unknown kind {self.kind!r}")
        if self.kind == "pairwise_critique" and self.outcome not in PAIRWISE_OUTCOMES:
            raise RecordError(f"assessment {self.id}: bad pairwise outcome {self.outcome!r}")
        if self.kind == "progress" and self.judgment not in PROGRESS_JUDGMENTS:
            raise RecordError(f"assessment {self.id}: bad progress judgment {self.judgment!r}")
        if not self.created_at:
            self.created_at = now_iso()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CompiledPackage:
    id: str
    node_id: str
    task_spec: dict                  # see compiler.py: inputs/environment/outputs/verification
    history_id: str = ""
    created_at: str = ""
    content_hash: str = ""

    def __post_init__(self):
        if not self.created_at:
            self.created_at = now_iso()

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------- append-only store
def _append(path: str, payload: dict) -> dict:
    payload["content_hash"] = content_hash(payload)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False) + "\n")
    return payload


def _read_all(path: str) -> list[dict]:
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


class RecordStore:
    """Read/validate/append the four linked-record registries for one run directory."""

    def __init__(self, task):
        self.task = task
        self._nodes_cache: dict[str, HypothesisNode] | None = None

    # ---- nodes ---------------------------------------------------------------
    def nodes(self, refresh: bool = False) -> dict[str, HypothesisNode]:
        if self._nodes_cache is None or refresh:
            self._nodes_cache = {}
            for d in _read_all(self.task.nodes_file()):
                d = {k: v for k, v in d.items() if k != "content_hash"}
                n = HypothesisNode(**d)
                self._nodes_cache[n.id] = n
        return self._nodes_cache

    def get_node(self, node_id: str) -> HypothesisNode | None:
        return self.nodes().get(node_id)

    def add_node(self, node: HypothesisNode) -> HypothesisNode:
        nodes = self.nodes()
        if node.id in nodes:
            raise RecordError(f"duplicate node id {node.id}")
        for p in node.parents:
            if p not in nodes:
                raise RecordError(f"node {node.id}: parent {p!r} not recorded (DAG violation)")
        _append(self.task.nodes_file(), node.to_dict())
        nodes[node.id] = node
        return node

    def set_node_status(self, node_id: str, status: str) -> None:
        """Append-only stores never mutate; status transitions are recorded as a new append
        of the same content with an updated ``status`` (still hash-linked via the node id)."""
        nodes = self.nodes()
        n = nodes.get(node_id)
        if n is None:
            raise RecordError(f"unknown node {node_id}")
        n.status = status
        _append(self.task.nodes_file(), n.to_dict())

    def ancestors(self, node_id: str) -> list[str]:
        nodes = self.nodes()
        seen: list[str] = []
        frontier = [node_id]
        while frontier:
            nid = frontier.pop()
            n = nodes.get(nid)
            if not n:
                continue
            for p in n.parents:
                if p not in seen:
                    seen.append(p)
                    frontier.append(p)
        return seen

    def local_family(self, node_id: str) -> set[str]:
        """Local scientific family F_loc(h): connected ancestry component (Appendix B.4)."""
        nodes = self.nodes()
        fam = {node_id}
        frontier = [node_id]
        while frontier:
            nid = frontier.pop()
            n = nodes.get(nid)
            if not n:
                continue
            for p in n.parents:
                if p not in fam:
                    fam.add(p)
                    frontier.append(p)
            for other in nodes.values():
                if nid in other.parents and other.id not in fam:
                    fam.add(other.id)
                    frontier.append(other.id)
        return fam

    # ---- contributions ---------------------------------------------------------
    def contributions(self) -> list[Contribution]:
        return [Contribution(**{k: v for k, v in d.items() if k != "content_hash"})
                for d in _read_all(self.task.contributions_file())]

    def add_contribution(self, c: Contribution) -> Contribution:
        if c.node_id not in self.nodes():
            raise RecordError(f"contribution {c.id}: unknown node {c.node_id!r}")
        _append(self.task.contributions_file(), c.to_dict())
        return c

    def contributions_for(self, node_id: str) -> list[Contribution]:
        return [c for c in self.contributions() if c.node_id == node_id]

    # ---- assessments ------------------------------------------------------------
    def assessments(self) -> list[Assessment]:
        return [Assessment(**{k: v for k, v in d.items() if k != "content_hash"})
                for d in _read_all(self.task.assessments_file())]

    def add_assessment(self, a: Assessment) -> Assessment:
        nodes = self.nodes()
        if a.subject_a not in nodes:
            raise RecordError(f"assessment {a.id}: unknown subject_a {a.subject_a!r}")
        if a.kind == "pairwise_critique" and a.subject_b not in nodes:
            raise RecordError(f"assessment {a.id}: unknown subject_b {a.subject_b!r}")
        _append(self.task.assessments_file(), a.to_dict())
        return a

    def pairwise_assessments(self) -> list[Assessment]:
        return [a for a in self.assessments() if a.kind == "pairwise_critique"]

    def progress_assessments(self) -> list[Assessment]:
        return [a for a in self.assessments() if a.kind == "progress"]

    # ---- compiled packages -------------------------------------------------------
    def compiled(self) -> list[CompiledPackage]:
        return [CompiledPackage(**{k: v for k, v in d.items() if k != "content_hash"})
                for d in _read_all(self.task.compiled_file())]

    def add_compiled(self, c: CompiledPackage) -> CompiledPackage:
        if c.node_id not in self.nodes():
            raise RecordError(f"compiled package {c.id}: unknown node {c.node_id!r}")
        _append(self.task.compiled_file(), c.to_dict())
        return c


def new_id(prefix: str, seq: int) -> str:
    return f"{prefix}-{int(seq):05d}-{int(time.time() * 1000) % 100000:05d}"
