"""Discovery tree (SPEC S4).

A discovery tree records one online rollout: a ``branch × attempt`` grid (paper App. B.2)
where attempt 0 of a branch is its root cell (opened from the baseline workspace) and
attempt ``k+1`` refines attempt ``k``. Each branch is a chain, so the structure is exactly
the §3 tree rooted at ``r`` with one child per opened branch.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable

SCHEMA_VERSION = 1
FAIL_CLASSES = ("ok", "no_artifact", "compile", "runtime", "timeout", "invalid", "env", "screened", "duplicate")


class TreeError(ValueError):
    pass


def cell_id(branch: int, attempt: int) -> str:
    return f"b{int(branch):02d}a{int(attempt):02d}"


def parse_cell(cid: str) -> tuple[int, int]:
    if not (isinstance(cid, str) and len(cid) == 6 and cid[0] == "b" and cid[3] == "a"):
        raise TreeError(f"bad cell id {cid!r}")
    try:
        return int(cid[1:3]), int(cid[4:6])
    except ValueError as e:
        raise TreeError(f"bad cell id {cid!r}") from e


@dataclass
class Node:
    id: str
    branch: int
    attempt: int
    parent_id: str | None
    seq: int
    round: int
    created_at: str = ""
    score: float | None = None
    raw_score: float | None = None
    valid: bool = False
    evaluated: bool = False
    fail_class: str = "no_artifact"
    error: str | None = None
    metrics: dict = field(default_factory=dict)
    tags: list = field(default_factory=list)
    artifact_hash: str | None = None
    agent_calls: int = 1
    cost: dict = field(default_factory=dict)
    # contribution record (DiscoveryRSI, arXiv:2610.23839 — 1.5.0): which harness produced this
    # attempt, and the model it was asked to use (if known). Defaults keep old tree.json files valid.
    harness: str = "claude"
    harness_model: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Node":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        n = cls(**known)
        if n.score is not None:
            s = float(n.score)
            if s != s or s in (float("inf"), float("-inf")):
                raise TreeError(f"node {n.id}: non-finite score")
            n.score = s
        if n.fail_class not in FAIL_CLASSES:
            raise TreeError(f"node {n.id}: unknown fail_class {n.fail_class!r}")
        b, a = parse_cell(n.id)
        if (b, a) != (n.branch, n.attempt):
            raise TreeError(f"node {n.id}: id/branch/attempt mismatch")
        return n


@dataclass
class Grid:
    branch_count: int
    refine_count: int
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class DiscoveryTree:
    """Frozen or growing tree. Nodes are chains per branch."""

    def __init__(self, iteration: int, grid: Grid, nodes: Iterable[Node] = (), meta: dict | None = None):
        self.iteration = int(iteration)
        self.grid = grid
        self.meta = dict(meta or {})
        self._nodes: dict[str, Node] = {}
        for n in nodes:
            self.add(n, check_parent=False)
        self._check()

    # ---- structure -------------------------------------------------------------
    def _check(self) -> None:
        for n in self._nodes.values():
            if n.attempt == 0:
                if n.parent_id is not None:
                    raise TreeError(f"root cell {n.id} must have parent_id null")
            else:
                exp = cell_id(n.branch, n.attempt - 1)
                if n.parent_id != exp or exp not in self._nodes:
                    raise TreeError(f"node {n.id}: parent must be {exp} and recorded")

    def add(self, node: Node, check_parent: bool = True) -> None:
        if node.id in self._nodes:
            raise TreeError(f"duplicate node {node.id}")
        if check_parent and node.attempt > 0:
            exp = cell_id(node.branch, node.attempt - 1)
            if node.parent_id != exp or exp not in self._nodes:
                raise TreeError(f"node {node.id}: parent {exp} not recorded")
        self._nodes[node.id] = node

    def __len__(self) -> int:
        return len(self._nodes)

    def __contains__(self, cid: str) -> bool:
        return cid in self._nodes

    def get(self, cid: str) -> Node | None:
        return self._nodes.get(cid)

    def nodes(self) -> list[Node]:
        return sorted(self._nodes.values(), key=lambda n: n.seq)

    def ids(self) -> list[str]:
        return [n.id for n in self.nodes()]

    def next_seq(self) -> int:
        return len(self._nodes)

    def branches(self) -> list[int]:
        return sorted({n.branch for n in self._nodes.values()})

    def depth(self, branch: int) -> int:
        """Number of recorded attempts on ``branch`` (0 if unopened)."""
        return sum(1 for n in self._nodes.values() if n.branch == branch)

    def child_of(self, cid: str) -> Node | None:
        b, a = parse_cell(cid)
        return self._nodes.get(cell_id(b, a + 1))

    def best(self) -> float | None:
        scores = [n.score for n in self._nodes.values() if n.score is not None]
        return max(scores) if scores else None

    def best_node(self) -> Node | None:
        cands = [n for n in self._nodes.values() if n.score is not None]
        return max(cands, key=lambda n: (n.score, -n.seq)) if cands else None

    # ---- persistence -----------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA_VERSION,
            "iteration": self.iteration,
            "grid": self.grid.to_dict(),
            "meta": self.meta,
            "nodes": [n.to_dict() for n in self.nodes()],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DiscoveryTree":
        if not isinstance(d, dict) or d.get("schema") != SCHEMA_VERSION:
            raise TreeError("unsupported tree schema")
        g = d.get("grid") or {}
        grid = Grid(int(g.get("branch_count", 0)), int(g.get("refine_count", 0)), str(g.get("reason", "")))
        nodes = [Node.from_dict(x) for x in d.get("nodes", [])]
        return cls(int(d.get("iteration", 0)), grid, nodes, d.get("meta"))

    def save(self, path: str) -> None:
        atomic_write_json(path, self.to_dict())

    @classmethod
    def load(cls, path: str) -> "DiscoveryTree":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def atomic_write_json(path: str, data: Any) -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True, allow_nan=False)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
