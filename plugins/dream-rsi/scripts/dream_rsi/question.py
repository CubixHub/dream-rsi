"""The Question facade (SPEC S5): the single decision interface shared by online rollout and replay.

Paper §3: "both the online and offline phases use this same decision interface but differ in the
transition that follows a selected batch". Here:

* ``mode="replay"``  — ``probe_batch`` reveals recorded cells deterministically (reveal rule §3).
* ``mode="online"``  — the *online stepper*: rounds already executed are replayed (and checked
  against the recorded batches, proving determinism); the first batch that needs unexecuted cells
  raises :class:`NeedExecution` carrying the batch. The harness then runs the discovery agents
  and calls the policy again from scratch.

Prefix visibility is enforced by construction: the policy receives a :class:`PolicyView` that
exposes only the observation/decision surface. The underlying tree is unreachable from it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict

from .tree import DiscoveryTree, Node, cell_id, parse_cell


class IllegalBatch(Exception):
    """The policy selected an illegal batch (B.2 hard constraints)."""


class NeedExecution(Exception):
    """Online stepper: this batch must be executed by real discovery agents."""

    def __init__(self, batch: list[str], round_index: int):
        super().__init__(f"need execution of {batch}")
        self.batch = list(batch)
        self.round_index = round_index


class PolicyNondeterministic(Exception):
    """Online stepper: the policy replayed its own prefix differently than it was recorded."""


@dataclass(frozen=True)
class Observation:
    cell_id: str
    branch: int
    attempt: int
    parent_id: str | None
    score: float | None
    evaluated: bool
    valid: bool
    fail_class: str
    error: str | None
    delta_vs_baseline: float | None
    delta_vs_parent: float | None
    n_valid: int | None
    n_total: int | None
    metrics: dict = None      # full node metrics (revealed with the node; variants put enrichments here)
    tags: tuple = ()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CellMeta:
    cell_id: str
    branch: int
    attempt: int
    parent_id: str | None
    seq: int | None            # creation order; None until revealed
    tags: tuple
    remaining_depth: int       # refinements still allowed after this cell under the grid bound


class Question:
    def __init__(self, tree: DiscoveryTree, mode: str, workers: int, round_limit: int,
                 baseline_score: float | None = None, executed_batches: list[list[str]] | None = None,
                 directions: list | None = None, error_head: int = 400):
        if mode not in ("online", "replay"):
            raise ValueError("mode must be online|replay")
        self.mode = mode
        self._tree = tree
        self._W = max(1, int(workers))
        self._round_limit = max(1, int(round_limit))
        self._baseline = baseline_score
        self._executed = [list(b) for b in (executed_batches or [])]
        self._directions = list(directions or [])
        self._error_head = error_head
        self.reset()

    # ---- state ------------------------------------------------------------------
    def reset(self) -> None:
        self._revealed: dict[str, Observation] = {}
        self._order: list[str] = []
        self._exhausted: set[int] = set()
        self._rounds = 0
        self._batches: list[list[str]] = []
        self._trail: list[dict] = []
        self.stop_reason = ""

    # ---- B.2 API ----------------------------------------------------------------
    def observed(self) -> dict[str, Observation]:
        return {k: self._revealed[k] for k in self._order}

    def legal_roots(self) -> list[str]:
        opened = self.opened_branches()
        out = []
        for b in range(self._tree.grid.branch_count):
            if b in opened or b in self._exhausted:
                continue
            out.append(cell_id(b, 0))
        return out

    def opened_branches(self) -> list[int]:
        return sorted({parse_cell(c)[0] for c in self._order})

    def _frontier(self, b: int) -> str | None:
        depth = sum(1 for c in self._order if parse_cell(c)[0] == b)
        if depth == 0 or b in self._exhausted:
            return None
        if depth > self._tree.grid.refine_count:      # attempts 0..refine_count
            return None
        return cell_id(b, depth)

    def legal_actions(self) -> list[str]:
        acts = list(self.legal_roots())
        for b in self.opened_branches():
            f = self._frontier(b)
            if f is not None:
                acts.append(f)
        return acts

    def meta(self, cid: str) -> CellMeta:
        b, a = parse_cell(cid)
        node = self._tree.get(cid) if cid in self._revealed else None
        tags = ()
        if a == 0 and b < len(self._directions) and self._directions[b]:
            tags = (str(self._directions[b]),)
        if node is not None and node.tags:
            tags = tags + tuple(node.tags)
        return CellMeta(cid, b, a, None if a == 0 else cell_id(b, a - 1),
                        node.seq if node is not None else None, tags,
                        max(0, self._tree.grid.refine_count - a))

    @property
    def baseline_score(self):
        return self._baseline

    @property
    def max_parallelism(self) -> int:
        return self._W

    @property
    def round_limit(self) -> int:
        return self._round_limit

    @property
    def rounds_used(self) -> int:
        return self._rounds

    @property
    def budget_spent(self) -> int:
        return len(self._order)

    @property
    def best_so_far(self):
        s = [o.score for o in self._revealed.values() if o.score is not None]
        return max(s) if s else None

    def batches(self) -> list[list[str]]:
        return [list(b) for b in self._batches]

    def probe_batch(self, cells, on_reveal=None) -> list[Observation]:
        batch = [str(c) for c in cells]
        legal = set(self.legal_actions())
        if not batch:
            return []
        if len(batch) > self._W:
            raise IllegalBatch(f"batch of {len(batch)} exceeds max_parallelism {self._W}")
        if len(set(batch)) != len(batch):
            raise IllegalBatch("duplicate ids in batch")
        for c in batch:
            if c not in legal:
                raise IllegalBatch(f"{c} is not a legal action (legal: {sorted(legal)})")
        if self._rounds >= self._round_limit:
            raise IllegalBatch("round limit exceeded")

        if self.mode == "online":
            return self._probe_online(batch, on_reveal)
        return self._probe_replay(batch, on_reveal)

    # ---- transitions ------------------------------------------------------------
    def _probe_replay(self, batch, on_reveal):
        legal = self.legal_actions()
        revealed = []
        for c in batch:
            node = self._tree.get(c)
            if node is None:
                self._exhausted.add(parse_cell(c)[0])
                continue
            revealed.append(self._reveal(node))
        self._rounds += 1
        self._batches.append(list(batch))
        self._trail.append({"round": self._rounds, "batch": list(batch),
                            "revealed": [o.cell_id for o in revealed],
                            "best_after": self.best_so_far,
                            "legal_before": len(legal), "workers": self._W})
        for o in revealed:
            if on_reveal is not None:
                on_reveal(o)
        return revealed

    def _probe_online(self, batch, on_reveal):
        k = self._rounds  # index of this round among executed batches
        if k < len(self._executed):
            if list(self._executed[k]) != list(batch):
                raise PolicyNondeterministic(
                    f"round {k + 1}: recorded batch {self._executed[k]} but policy chose {batch}")
            revealed = []
            for c in batch:
                node = self._tree.get(c)
                if node is None:
                    raise PolicyNondeterministic(f"round {k + 1}: recorded cell {c} missing from tree")
                revealed.append(self._reveal(node))
            self._rounds += 1
            self._batches.append(list(batch))
            for o in revealed:
                if on_reveal is not None:
                    on_reveal(o)
            return revealed
        raise NeedExecution(batch, k)

    def _reveal(self, node: Node) -> Observation:
        parent = self._tree.get(node.parent_id) if node.parent_id else None
        parent_score = parent.score if parent is not None else self._baseline
        dvb = None if (node.score is None or self._baseline is None) else node.score - self._baseline
        dvp = None if (node.score is None or parent_score is None) else node.score - parent_score
        m = node.metrics or {}
        obs = Observation(
            cell_id=node.id, branch=node.branch, attempt=node.attempt, parent_id=node.parent_id,
            score=node.score, evaluated=bool(node.evaluated), valid=bool(node.valid),
            fail_class=node.fail_class,
            error=(node.error[: self._error_head] if node.error else None),
            delta_vs_baseline=dvb, delta_vs_parent=dvp,
            n_valid=_int_or_none(m.get("n_valid")), n_total=_int_or_none(m.get("n_total")),
            metrics=dict(m), tags=tuple(node.tags or ()),
        )
        self._revealed[node.id] = obs
        self._order.append(node.id)
        return obs

    # ---- harness side -----------------------------------------------------------
    @property
    def view(self) -> "PolicyView":
        return PolicyView(self)

    def revealed_ids(self) -> list[str]:
        return list(self._order)

    def all_revealed(self) -> bool:
        return len(self._order) >= len(self._tree)

    def trail(self) -> list[dict]:
        return list(self._trail)


def _int_or_none(v):
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


class PolicyView:
    """What the policy is handed. Only the observation/decision surface is reachable."""

    __slots__ = ("_q",)

    def __init__(self, q: Question):
        object.__setattr__(self, "_q", q)

    def __setattr__(self, k, v):
        raise AttributeError("read-only view")

    def reset(self): return self._q.reset()
    def observed(self): return self._q.observed()
    def legal_actions(self): return self._q.legal_actions()
    def legal_roots(self): return self._q.legal_roots()
    def opened_branches(self): return self._q.opened_branches()
    def meta(self, cid): return self._q.meta(cid)
    def probe_batch(self, cells, on_reveal=None): return self._q.probe_batch(cells, on_reveal)
    def batches(self): return self._q.batches()

    @property
    def baseline_score(self): return self._q.baseline_score
    @property
    def max_parallelism(self): return self._q.max_parallelism
    @property
    def round_limit(self): return self._q.round_limit
    @property
    def rounds_used(self): return self._q.rounds_used
    @property
    def budget_spent(self): return self._q.budget_spent
    @property
    def best_so_far(self): return self._q.best_so_far
    @property
    def stop_reason(self): return self._q.stop_reason

    def __repr__(self):
        return f"<Question mode={self._q.mode} revealed={self._q.budget_spent} rounds={self._q.rounds_used}>"
