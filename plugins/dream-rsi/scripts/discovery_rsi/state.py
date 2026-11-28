"""The DiscoveryRSI ``step()`` state machine (docs/DISCOVERY-RSI.md S3).

Mirrors ``dream_rsi.cli``'s design: ``compute_step`` performs every deterministic action (DAG
writes, scoring, credit, selection) and returns exactly one action for the orchestrating session
to carry out. Reuses ``dream_rsi.state`` (State/log_event/RunLock/now_iso) directly -- there is no
reason to reimplement a run-lock or event log.

Phases, one DiscoveryRSI cycle (paper Algorithm 1's ``k``):

``research``  -- rounds of Lead -> {Generation, Evolution} -> blinded Critique -> Progress,
                 growing the linked-record DAG (Section 3.1).
``compile``   -- Select(G_k) + Compiler turns chosen hypotheses into investigation packages
                 (Section 3.2).
``credit``    -- pure-Python hypothesis credit optimization over the recorded assessments
                 (Section 3.3, Appendix B) -- no agent call.
``replay``    -- harness replay: diagnose, propose a role-prompt-set edit (agent call), accept
                 via matched development evaluation (Section 3.4, Appendix A.4).
``rediscover``-- bump the cycle and return to ``research`` with fresh questions, or ``done``
                 once ``max_cycles`` is reached (Section 3.5, Algorithm 1).
"""
from __future__ import annotations

import os
import random

from dream_rsi.state import State, log_event, now_iso, RunLock, LockHeld
from dream_rsi.tree import atomic_write_json, read_json
from dream_rsi import workers as W

from . import roles as R
from . import memory as M
from . import harness as H
from . import credit as C
from .compiler import compile_investigation
from .config import Task
from .records import RecordStore, HypothesisNode, Contribution, Assessment, CompiledPackage, new_id

SUBSTEPS = ("lead", "develop", "critique", "progress")


class StateError(RuntimeError):
    pass


def default_state() -> dict:
    return {"schema": 1, "cycle": 0, "round": 0, "phase": "research", "substep": "lead",
            "target_cycles": 1, "completed_cycles": 0, "started_at": now_iso(),
            "updated_at": now_iso(), "last_error": None, "cognee_ingested": False,
            "cost": {"role_calls": 0, "replay_dev_eval_runs": 0}}


def _state_load(task: Task) -> State:
    st = State(task.state_file())
    if not st.data or "cycle" not in st.data:
        st.data = default_state()
        st.save()
    return st


def _logger(task: Task):
    def log(event, **f):
        log_event(task.log_file(), event, **f)
    return log


def _round_dir(task: Task, cycle: int, round_: int) -> str:
    return os.path.join(task.cycle_dir(cycle), f"round_{round_:03d}")


def _round_state_path(task: Task, cycle: int, round_: int) -> str:
    return os.path.join(_round_dir(task, cycle, round_), "round_state.json")


def _logger_wrap(log):
    def warn(msg):
        log("memory_warning", message=msg)
    return warn


# ------------------------------------------------------------------ cell helpers
def _cell(round_dir: str, name: str) -> dict:
    return {"prompt_file": os.path.join(round_dir, f"{name}.prompt.md"),
            "output_file": os.path.join(round_dir, f"{name}.output.json")}


def _pending(cells: list[dict]) -> list[dict]:
    return [c for c in cells if not os.path.isfile(c["output_file"])]


# ------------------------------------------------------------------ mixed worker pool (mirrors
# dream_rsi.rollout.materialize_batch: one deterministic, position-based assignment per batch,
# recomputed -- never persisted -- from (pool, index) so every later step() call agrees with the
# first one without extra state).
def _pool(task: Task, warn) -> list[str]:
    return task.worker_pool_expanded(warn=warn)


def _pick(pool: list[str], index: int, avoid: tuple[str, ...] | None = None) -> str:
    """``pick_worker(pool, index)``, with a best-effort nudge away from ``avoid`` (Critique: a
    reviewer should preferably not be the same harness that authored either hypothesis it judges,
    when the pool allows it -- paper-adjacent independence, not a hard guarantee: if every pool
    member collides with ``avoid`` the plain round-robin pick is kept, documented here rather than
    silently failing)."""
    h = W.pick_worker(pool, index)
    if avoid:
        avoid_set = {a for a in avoid if a}
        if h in avoid_set and len(set(pool)) > 1:
            for step in range(1, len(pool)):
                cand = W.pick_worker(pool, index + step)
                if cand not in avoid_set:
                    return cand
    return h


def _spawn_action(task: Task, cycle: int, round_: int, substep: str, cells: list[dict]) -> dict:
    todo = _pending(cells)
    return {"action": "spawn_roles", "cycle": cycle, "round": round_, "substep": substep,
            "cells": [{"id": c["id"], "role": c["role"], "prompt_file": c["prompt_file"],
                      "output_file": c["output_file"], "harness": c.get("harness", "claude"),
                      "model": task.role_model(c["role"], harness=c.get("harness")),
                      "max_turns": task.role_max_turns(c["role"]),
                      "agent_type": f"dream-rsi:discoveryrsi-{c['role'].replace('_', '-')}"} for c in todo],
            "all_cells": cells,
            "message": (f"DiscoveryRSI cycle {cycle} round {round_} ({substep}): spawn one agent per listed "
                        f"cell, ALL in one message, run_in_background=true; wait for all; then run "
                        f"`discoveryrsi step` again." if todo else
                        "all cells already have output; run `discoveryrsi step` to process them")}


# ------------------------------------------------------------------ main state machine
def compute_step(task: Task, dry: bool = False, force: bool = False) -> dict:
    st = _state_load(task)
    if dry:
        return _advance(task, st, dry=True, force=force)
    lock = RunLock(task.path("LOCK"), owner="discoveryrsi-step", ttl_sec=3600.0)
    try:
        lock.acquire()
    except LockHeld as e:
        return {"action": "busy", "owner": e.owner, "retry_after_sec": 5}
    try:
        return _advance(task, st, dry=False, force=force)
    finally:
        lock.release()


def _advance(task: Task, st: State, dry: bool, force: bool) -> dict:
    log = _logger(task)
    store = RecordStore(task)
    H.ensure_v0_recorded(task)

    for _ in range(256):
        phase = st["phase"]
        cycle, round_ = int(st["cycle"]), int(st["round"])

        if phase == "research":
            result = _step_research(task, st, store, log, dry, force)
            if result is not None:
                return result
            continue

        if phase == "compile":
            result = _step_compile(task, st, store, log, dry, force)
            if result is not None:
                return result
            continue

        if phase == "credit":
            if dry:
                return {"action": "credit", "cycle": cycle, "message": "credit optimization will run (pure python)"}
            ledger = C.compute_ledger(store, task["credit"])
            atomic_write_json(task.credit_ledger_file(cycle), ledger.to_dict())
            log("credit_computed", cycle=cycle, n_hypotheses=len(ledger.hypothesis_weights),
                n_histories=len(ledger.trajectory_weights))
            st.set(phase="replay" if task["harness_replay"].get("enabled", True) else "rediscover", substep="diagnose")
            continue

        if phase == "replay":
            result = _step_replay(task, st, store, log, dry)
            if result is not None:
                return result
            continue

        if phase == "rediscover":
            if dry:
                return {"action": "rediscover", "cycle": cycle, "message": "cycle will advance"}
            completed = int(st["completed_cycles"]) + 1
            if completed >= int(st["target_cycles"]):
                st.set(completed_cycles=completed, phase="done")
            else:
                st.set(completed_cycles=completed, cycle=cycle + 1, round=0, phase="research", substep="lead")
            continue

        if phase == "done":
            if not dry and not st.get("cognee_ingested"):
                from . import memory_cognee as MCW
                warn = _logger_wrap(log)
                try:
                    result = MCW.maybe_ingest_end_of_run(task, warn=warn)
                except Exception as e:  # noqa: BLE001 -- memory must never block "done"
                    result = {"skipped": True, "reason": f"{type(e).__name__}: {e}"}
                log("cognee_ingest_end_of_run", **{k: v for k, v in result.items() if k != "materials"})
                st.set(cognee_ingested=True)
            return {"action": "done", "message": "DiscoveryRSI run complete", "report": _brief(task, st, store)}

    raise StateError("step did not converge (internal)")


# ------------------------------------------------------------------ research phase
def _step_research(task: Task, st: State, store: RecordStore, log, dry: bool, force: bool):
    cycle, round_, substep = int(st["cycle"]), int(st["round"]), st["substep"]
    rdir = _round_dir(task, cycle, round_)
    rs = read_json(_round_state_path(task, cycle, round_)) or {}
    harness_v = H.current_version(task)
    prompts_dir = H.current_prompts_dir(task)
    questions = task.questions()
    question = questions[cycle % len(questions)] if questions else ""
    warn = _logger_wrap(log)

    pool = _pool(task, warn)

    if substep == "lead":
        lead_harness = _pick(pool, 0)
        cell = {"id": f"c{cycle:03d}r{round_:03d}-lead", "role": "lead", "harness": lead_harness,
                **_cell(rdir, "lead")}
        if not os.path.isfile(cell["prompt_file"]):
            os.makedirs(rdir, exist_ok=True)
            recall = M.render_recall_section(task, "lead", M.build_recall_query(task, question), warn,
                                             harness=lead_harness)
            text = R.render("lead", {"question": question, "dag_summary": R.dag_summary(store.nodes()),
                                      "memory_recall": recall, "fanout": task["fanout"],
                                      "output_file": cell["output_file"]}, prompts_dir=prompts_dir)
            with open(cell["prompt_file"], "w", encoding="utf-8") as f:
                f.write(text)
        if not os.path.isfile(cell["output_file"]):
            if dry:
                return _spawn_action(task, cycle, round_, "lead", [cell])
            if force:
                atomic_write_json(cell["output_file"], {"directions": [], "rationale": "forced empty (no agent output)"})
            else:
                return _spawn_action(task, cycle, round_, "lead", [cell])
        try:
            lead_out = R.validate_output("lead", cell["output_file"])
        except R.RoleError as e:
            log("role_output_invalid", role="lead", cycle=cycle, round=round_, error=str(e))
            lead_out = {"directions": []}
        rs["lead_cell_id"] = cell["id"]
        rs["directions"] = lead_out.get("directions", [])[: task["fanout"]]
        atomic_write_json(_round_state_path(task, cycle, round_), rs)
        st.set(substep="develop")
        return None

    if substep == "develop":
        directions = rs.get("directions", [])
        cells = []
        for i, d in enumerate(directions):
            role = d.get("assignment") if d.get("assignment") in ("generation", "evolution") else "generation"
            cells.append({"id": f"c{cycle:03d}r{round_:03d}-dev{i:02d}", "role": role, "harness": _pick(pool, i),
                          "direction_idx": i, **_cell(rdir, f"develop.{i:02d}")})
        if not cells:
            log("round_recorded", cycle=cycle, round=round_, hypotheses_produced=0, fanout=task["fanout"])
            st.set(substep="critique")
            return None
        if not all(os.path.isfile(c["prompt_file"]) for c in cells):
            for i, (c, d) in enumerate(zip(cells, directions)):
                if os.path.isfile(c["prompt_file"]):
                    continue
                recall = M.render_recall_section(task, c["role"], M.build_recall_query(task, question), warn,
                                                 harness=c["harness"])
                if c["role"] == "evolution":
                    parents = d.get("parents", [])
                    pd = "\n\n".join(f"### {p}\n{_node_detail(store, p)}" for p in parents) or "(no parents recorded)"
                    pa = "\n".join(_assessment_summary(store, p) for p in parents) or "(no assessments recorded yet)"
                    text = R.render("evolution", {"assignment_brief": d.get("brief", ""), "parents_detail": pd,
                                                   "parent_assessments": pa, "memory_recall": recall,
                                                   "output_file": c["output_file"]}, prompts_dir=prompts_dir)
                else:
                    text = R.render("generation", {"assignment_brief": d.get("brief", ""), "question": question,
                                                    "context_summary": R.dag_summary(store.nodes(), 1200),
                                                    "memory_recall": recall, "output_file": c["output_file"]},
                                     prompts_dir=prompts_dir)
                os.makedirs(rdir, exist_ok=True)
                with open(c["prompt_file"], "w", encoding="utf-8") as f:
                    f.write(text)
        if _pending(cells) and not force:
            if dry:
                return _spawn_action(task, cycle, round_, "develop", cells)
            return _spawn_action(task, cycle, round_, "develop", cells)
        produced = 0
        node_ids_by_cell = rs.get("node_ids_by_cell", {})
        for c, d in zip(cells, directions):
            if c["id"] in node_ids_by_cell:
                produced += 1
                continue
            if not os.path.isfile(c["output_file"]):
                log("role_output_invalid", role=c["role"], cycle=cycle, round=round_, error="no output (forced)")
                continue
            try:
                out = R.validate_output(c["role"], c["output_file"])
            except R.RoleError as e:
                log("role_output_invalid", role=c["role"], cycle=cycle, round=round_, error=str(e))
                continue
            node = HypothesisNode(
                id=new_id("h", len(store.nodes()) + 1), claim=out.get("claim", ""),
                investigation_plan=out.get("investigation_plan", ""),
                decision_criteria=dict(out.get("decision_criteria") or {}),
                alternative_explanations=list(out.get("alternative_explanations") or []),
                evidence=list(out.get("evidence") or []), parents=list(d.get("parents") or []),
                operation=d.get("operation", "generate"), history_id=c["id"], harness=f"v{harness_v:03d}",
                cli_harness=c["harness"], model=task.role_model(c["role"], harness=c["harness"]),
                round=round_, cycle=cycle, status="proposed")
            store.add_node(node)
            store.add_contribution(Contribution(id=new_id("ct", len(store.contributions()) + 1), node_id=node.id,
                                                history_id=c["id"], role=c["role"], contribution_type="proposal",
                                                prompt_file=c["prompt_file"], output_file=c["output_file"],
                                                cli_harness=c["harness"]))
            lead_cell_id = rs.get("lead_cell_id")
            if lead_cell_id:
                lead_cell = {"prompt_file": os.path.join(rdir, "lead.prompt.md"),
                            "output_file": os.path.join(rdir, "lead.output.json")}
                store.add_contribution(Contribution(id=new_id("ct", len(store.contributions()) + 1), node_id=node.id,
                                                    history_id=lead_cell_id, role="lead",
                                                    contribution_type="coordination_decision",
                                                    prompt_file=lead_cell["prompt_file"], output_file=lead_cell["output_file"],
                                                    cli_harness=_pick(pool, 0)))
            node_ids_by_cell[c["id"]] = node.id
            produced += 1
        rs["node_ids_by_cell"] = node_ids_by_cell
        atomic_write_json(_round_state_path(task, cycle, round_), rs)
        log("round_recorded", cycle=cycle, round=round_, hypotheses_produced=produced, fanout=task["fanout"])
        st.set(substep="critique")
        return None

    if substep == "critique":
        # Pair this round's new hypotheses against the whole cycle's DAG so far (not just this
        # round's siblings) -- a round that only produces one node still gets compared to earlier
        # rounds, which is what actually feeds the credit model's pairwise ratings.
        all_node_ids = list(store.nodes().keys())
        pairs = rs.get("critique_pairs")
        if pairs is None:
            pairs = _make_pairs(all_node_ids, int(task["critique_pairs"]), seed=f"{cycle}:{round_}")
            rs["critique_pairs"] = pairs
            atomic_write_json(_round_state_path(task, cycle, round_), rs)
        def _author_harness(nid: str) -> str:
            n = store.get_node(nid)
            return n.cli_harness if n else ""

        cells = []
        for i, p in enumerate(pairs):
            author_a, author_b = _author_harness(p["left"]), _author_harness(p["right"])
            cells.append({"id": f"c{cycle:03d}r{round_:03d}-crit{i:02d}", "role": "critique", "pair": p,
                          "harness": _pick(pool, i, avoid=(author_a, author_b)),
                          **_cell(rdir, f"critique.{i:02d}")})
        if not cells:
            st.set(substep="progress")
            return None
        if not all(os.path.isfile(c["prompt_file"]) for c in cells):
            for c in cells:
                if os.path.isfile(c["prompt_file"]):
                    continue
                a_id, b_id, swap = c["pair"]["left"], c["pair"]["right"], c["pair"]["swapped"]
                node_a = store.get_node(a_id if not swap else b_id)
                node_b = store.get_node(b_id if not swap else a_id)
                recall = M.render_recall_section(task, "critique", M.build_recall_query(task, question), warn,
                                                 harness=c["harness"])
                text = R.render("critique", {"rubric": R.render_rubric(),
                                              "hypothesis_a": _fmt_blind(node_a, task), "hypothesis_b": _fmt_blind(node_b, task),
                                              "memory_recall": recall, "output_file": c["output_file"]},
                                 prompts_dir=prompts_dir)
                os.makedirs(rdir, exist_ok=True)
                with open(c["prompt_file"], "w", encoding="utf-8") as f:
                    f.write(text)
        if _pending(cells) and not force:
            return _spawn_action(task, cycle, round_, "critique", cells)
        recorded = set(rs.get("critique_recorded", []))
        for c in cells:
            if c["id"] in recorded:
                continue
            if not os.path.isfile(c["output_file"]):
                log("role_output_invalid", role="critique", cycle=cycle, round=round_, error="no output (forced)")
                recorded.add(c["id"])
                continue
            try:
                out = R.validate_output("critique", c["output_file"])
            except R.RoleError as e:
                log("role_output_invalid", role="critique", cycle=cycle, round=round_, error=str(e))
                recorded.add(c["id"])
                continue
            left, right, swap = c["pair"]["left"], c["pair"]["right"], c["pair"]["swapped"]
            outcome = out.get("outcome", "insufficient_evidence")
            if swap and outcome in ("a", "b"):
                outcome = "b" if outcome == "a" else "a"
            store.add_assessment(Assessment(id=new_id("as", len(store.assessments()) + 1), kind="pairwise_critique",
                                            history_id=c["id"], subject_a=left, subject_b=right, outcome=outcome,
                                            rubric=dict(out.get("rubric") or {}), blinded=True))
            recorded.add(c["id"])
        rs["critique_recorded"] = sorted(recorded)
        atomic_write_json(_round_state_path(task, cycle, round_), rs)
        st.set(substep="progress")
        return None

    if substep == "progress":
        node_ids_by_cell = rs.get("node_ids_by_cell", {})
        revisions = [(cid, nid) for cid, nid in node_ids_by_cell.items() if (store.get_node(nid) and store.get_node(nid).parents)]
        cells = [{"id": f"c{cycle:03d}r{round_:03d}-prog{i:02d}", "role": "progress", "node_id": nid,
                  "harness": _pick(pool, i), **_cell(rdir, f"progress.{i:02d}")}
                 for i, (cid, nid) in enumerate(revisions)]
        if not cells:
            _advance_round(task, st, cycle, round_)
            return None
        if not all(os.path.isfile(c["prompt_file"]) for c in cells):
            for c in cells:
                if os.path.isfile(c["prompt_file"]):
                    continue
                node = store.get_node(c["node_id"])
                pd = "\n\n".join(f"### {p}\n{_node_detail(store, p)}" for p in node.parents)
                recall = M.render_recall_section(task, "progress", M.build_recall_query(task, question), warn,
                                                 harness=c["harness"])
                text = R.render("progress", {"parents_detail": pd, "revision_detail": _node_detail(store, node.id),
                                              "memory_recall": recall, "output_file": c["output_file"]},
                                 prompts_dir=prompts_dir)
                os.makedirs(rdir, exist_ok=True)
                with open(c["prompt_file"], "w", encoding="utf-8") as f:
                    f.write(text)
        if _pending(cells) and not force:
            return _spawn_action(task, cycle, round_, "progress", cells)
        recorded = set(rs.get("progress_recorded", []))
        for c in cells:
            if c["id"] in recorded:
                continue
            if not os.path.isfile(c["output_file"]):
                log("role_output_invalid", role="progress", cycle=cycle, round=round_, error="no output (forced)")
                recorded.add(c["id"])
                continue
            try:
                out = R.validate_output("progress", c["output_file"])
            except R.RoleError as e:
                log("role_output_invalid", role="progress", cycle=cycle, round=round_, error=str(e))
                recorded.add(c["id"])
                continue
            store.add_assessment(Assessment(id=new_id("as", len(store.assessments()) + 1), kind="progress",
                                            history_id=c["id"], subject_a=c["node_id"], judgment=out.get("judgment", ""),
                                            blinded=False))
            recorded.add(c["id"])
        rs["progress_recorded"] = sorted(recorded)
        atomic_write_json(_round_state_path(task, cycle, round_), rs)
        _advance_round(task, st, cycle, round_)
        return None

    raise StateError(f"unknown research substep {substep!r}")


def _advance_round(task: Task, st: State, cycle: int, round_: int) -> None:
    if round_ + 1 >= int(task["rounds"]):
        st.set(phase="compile", substep="select")
    else:
        st.set(round=round_ + 1, substep="lead")


def _make_pairs(node_ids: list[str], n_pairs: int, seed: str) -> list[dict]:
    if len(node_ids) < 2:
        return []
    rng = random.Random(seed)
    pairs = []
    pool = list(node_ids)
    for i in range(n_pairs):
        if len(pool) < 2:
            pool = list(node_ids)
        a, b = rng.sample(pool, 2)
        swapped = rng.random() < 0.5
        pairs.append({"left": a, "right": b, "swapped": swapped})
    return pairs


def _node_detail(store: RecordStore, node_id: str) -> str:
    n = store.get_node(node_id)
    if not n:
        return "(missing)"
    dc = n.decision_criteria
    return (f"claim: {n.claim}\ninvestigation_plan: {n.investigation_plan}\n"
            f"decision_criteria: support={dc.get('support', '')}; weaken={dc.get('weaken', '')}; "
            f"unclear={dc.get('unclear', '')}\nalternative_explanations: {n.alternative_explanations}\n"
            f"evidence: {n.evidence}")


def _fmt_blind(node, task=None) -> str:
    b = R.blind_hypothesis(node.to_dict(), task=task)
    dc = b.get("decision_criteria") or {}
    return (f"claim: {b.get('claim', '')}\ninvestigation_plan: {b.get('investigation_plan', '')}\n"
            f"decision_criteria: support={dc.get('support', '')}; weaken={dc.get('weaken', '')}; "
            f"unclear={dc.get('unclear', '')}\nalternative_explanations: {b.get('alternative_explanations')}\n"
            f"evidence: {b.get('evidence')}")


def _assessment_summary(store: RecordStore, node_id: str) -> str:
    bits = []
    for a in store.pairwise_assessments():
        if node_id in (a.subject_a, a.subject_b):
            bits.append(f"- pairwise vs {a.subject_b if a.subject_a == node_id else a.subject_a}: {a.outcome}")
    for a in store.progress_assessments():
        if a.subject_a == node_id:
            bits.append(f"- progress: {a.judgment}")
    return "\n".join(bits) or "(none recorded)"


# ------------------------------------------------------------------ compile phase
def _select_for_compile(task: Task, store: RecordStore) -> list[str]:
    nodes = store.nodes()
    scores = {}
    for nid, n in nodes.items():
        rubric_vals = []
        for a in store.pairwise_assessments():
            if nid in (a.subject_a, a.subject_b):
                rubric_vals.extend(float(v) for v in (a.rubric or {}).values() if isinstance(v, (int, float)))
        scores[nid] = (sum(rubric_vals) / len(rubric_vals)) if rubric_vals else 0.0
    ranked = sorted(nodes.keys(), key=lambda nid: (scores[nid], nodes[nid].created_at), reverse=True)
    return ranked[: int(task["select_top_n"])]


def _step_compile(task: Task, st: State, store: RecordStore, log, dry: bool, force: bool):
    cycle = int(st["cycle"])
    cdir = os.path.join(task.cycle_dir(cycle), "compile")
    cs = read_json(os.path.join(cdir, "compile_state.json")) or {}
    selected = cs.get("selected")
    if selected is None:
        selected = _select_for_compile(task, store)
        cs["selected"] = selected
        os.makedirs(cdir, exist_ok=True)
        atomic_write_json(os.path.join(cdir, "compile_state.json"), cs)
    if not selected:
        log("compile_skipped", cycle=cycle, reason="no hypotheses to select")
        st.set(phase="credit")
        return None
    prompts_dir = H.current_prompts_dir(task)
    warn = _logger_wrap(log)
    pool = _pool(task, warn)
    cells = [{"id": f"c{cycle:03d}-compile{i:02d}", "role": "compiler", "node_id": nid, "harness": _pick(pool, i),
              **_cell(cdir, f"compile.{i:02d}")} for i, nid in enumerate(selected)]
    if not all(os.path.isfile(c["prompt_file"]) for c in cells):
        for c in cells:
            if os.path.isfile(c["prompt_file"]):
                continue
            node = store.get_node(c["node_id"])
            skeleton = compile_investigation(node.to_dict(), task["compiler"])
            recall = M.render_recall_section(task, "compiler", M.build_recall_query(task), warn, harness=c["harness"])
            text = R.render("compiler", {"hypothesis_detail": _node_detail(store, node.id),
                                          "task_spec_skeleton": __import__("json").dumps(skeleton, indent=2),
                                          "memory_recall": recall, "output_file": c["output_file"]},
                             prompts_dir=prompts_dir)
            with open(c["prompt_file"], "w", encoding="utf-8") as f:
                f.write(text)
    if _pending(cells) and not force:
        return _spawn_action(task, cycle, 0, "compile", cells)
    recorded = set(cs.get("recorded", []))
    for c in cells:
        if c["id"] in recorded:
            continue
        if not os.path.isfile(c["output_file"]):
            log("role_output_invalid", role="compiler", cycle=cycle, error="no output (forced)")
            recorded.add(c["id"])
            continue
        try:
            out = R.validate_output("compiler", c["output_file"])
        except R.RoleError as e:
            log("role_output_invalid", role="compiler", cycle=cycle, error=str(e))
            recorded.add(c["id"])
            continue
        store.add_compiled(CompiledPackage(id=new_id("cp", len(store.compiled()) + 1), node_id=c["node_id"],
                                           task_spec=out, history_id=c["id"]))
        store.set_node_status(c["node_id"], "compiled")
        recorded.add(c["id"])
    cs["recorded"] = sorted(recorded)
    atomic_write_json(os.path.join(cdir, "compile_state.json"), cs)
    st.set(phase="credit")
    return None


# ------------------------------------------------------------------ harness replay phase
def _step_replay(task: Task, st: State, store: RecordStore, log, dry: bool):
    cycle = int(st["cycle"])
    substep = st["substep"]
    hdir = task.path("harness", f"cycle_{cycle:03d}")

    if substep == "diagnose":
        if dry:
            return {"action": "harness_diagnose", "cycle": cycle}
        log_events = []
        if os.path.isfile(task.log_file()):
            import json as _json
            with open(task.log_file(), "r", encoding="utf-8") as f:
                log_events = [_json.loads(ln) for ln in f if ln.strip()]
        diagnosis = H.diagnose(task, store, log_events)
        os.makedirs(hdir, exist_ok=True)
        atomic_write_json(os.path.join(hdir, "diagnosis.json"), diagnosis.to_dict())
        log("harness_diagnosed", cycle=cycle, summary=diagnosis.summary)
        st.set(substep="propose")
        return None

    if substep == "propose":
        diagnosis = read_json(os.path.join(hdir, "diagnosis.json")) or {}
        if not diagnosis.get("summary") or diagnosis.get("summary", "").startswith("no failure"):
            log("harness_replay_skipped", cycle=cycle, reason="nothing to diagnose")
            st.set(phase="rediscover", substep="")
            return None
        from .harness import Diagnosis as _D
        d = _D(**{k: v for k, v in diagnosis.items() if k != "summary"}, summary=diagnosis.get("summary", ""))
        warn = _logger_wrap(log)
        editor_harness = _pick(_pool(task, warn), 0)
        cell = {"id": f"c{cycle:03d}-harness-editor", "role": "harness_editor", "harness": editor_harness,
                "prompt_file": os.path.join(hdir, "editor.prompt.md"), "output_file": os.path.join(hdir, "editor.output.json")}
        if not os.path.isfile(cell["prompt_file"]):
            text = H.render_editor_prompt(task, d, cell["output_file"], warn=warn, harness=editor_harness)
            with open(cell["prompt_file"], "w", encoding="utf-8") as f:
                f.write(text)
        if not os.path.isfile(cell["output_file"]):
            return _spawn_action(task, cycle, 0, "harness_editor", [cell])
        try:
            patches_doc = R.validate_output("harness_editor", cell["output_file"])
        except R.RoleError as e:
            log("role_output_invalid", role="harness_editor", cycle=cycle, error=str(e))
            st.set(phase="rediscover", substep="")
            return None
        candidate_v = H.apply_patches(task, patches_doc)
        if candidate_v is None:
            # template-integrity guard rejected the candidate (missing a required $placeholder);
            # already recorded in harness/lineage.json by apply_patches -- nothing to dev-eval.
            log("harness_candidate_rejected", cycle=cycle, reason="template_integrity_guard")
            st.set(phase="rediscover", substep="")
            return None
        atomic_write_json(os.path.join(hdir, "candidate.json"), {"version": candidate_v})
        log("harness_candidate_proposed", cycle=cycle, version=candidate_v)
        st.set(substep="accept")
        return None

    if substep == "accept":
        cand = read_json(os.path.join(hdir, "candidate.json"))
        if not cand:
            st.set(phase="rediscover", substep="")
            return None
        if dry:
            return {"action": "harness_accept", "cycle": cycle, "candidate_version": cand["version"],
                    "message": "matched development evaluation will run headless worker sub-cycles"}
        import functools
        from .engines import run_isolated_research
        bound_runner = functools.partial(run_isolated_research, base_task=task)
        verdict = H.accept(task, cand["version"], bound_runner, log)
        st.data.setdefault("cost", {})
        st.data["cost"]["replay_dev_eval_runs"] = st.data["cost"].get("replay_dev_eval_runs", 0) + 1
        st.save()
        atomic_write_json(os.path.join(hdir, "verdict.json"), verdict)
        st.set(phase="rediscover", substep="")
        return None

    raise StateError(f"unknown replay substep {substep!r}")


def _harness_table(task: Task, store: RecordStore) -> str:
    """Per-CLI-harness breakdown (contributions, accepted hypotheses, credit share) for the
    mixed-worker-pool report -- grouped by ``Contribution.cli_harness``/``HypothesisNode.
    cli_harness``, never by the paper's own ``harness`` (role-prompt-set version)."""
    contributions = store.contributions()
    nodes = store.nodes()
    try:
        ledger = C.compute_ledger(store, task["credit"])
    except Exception:  # noqa: BLE001 -- a report must never fail to render
        ledger = None

    def bucket(stats: dict, h: str) -> dict:
        return stats.setdefault(h or "unknown", {"contributions": 0, "accepted_hypotheses": 0, "credit_share": 0.0})

    stats: dict = {}
    for c in contributions:
        bucket(stats, c.cli_harness)["contributions"] += 1
    for n in nodes.values():
        if n.status in ("compiled", "selected"):
            bucket(stats, n.cli_harness)["accepted_hypotheses"] += 1
    if ledger:
        hist_harness = {c.history_id: (c.cli_harness or "unknown") for c in contributions}
        for hist_id, w in ledger.balanced.items():
            bucket(stats, hist_harness.get(hist_id, "unknown"))["credit_share"] += w
    if not stats:
        return ""
    lines = ["", "| harness | contributions | accepted hypotheses | credit share |", "|---|---|---|---|"]
    for h in sorted(stats):
        s = stats[h]
        lines.append(f"| {h} | {s['contributions']} | {s['accepted_hypotheses']} | {s['credit_share']:.3f} |")
    return "\n".join(lines)


def _brief(task: Task, st: State, store: RecordStore) -> str:
    n = store.nodes()
    lines = [f"# DiscoveryRSI report: {task['name']}", "",
              f"cycles completed: {st['completed_cycles']}/{st['target_cycles']}",
              f"hypotheses recorded: {len(n)}",
              f"compiled investigation packages: {len(store.compiled())}",
              f"harness version in use: v{H.current_version(task):03d}",
              _harness_table(task, store)]
    return "\n".join(lines)


def brief(task: Task, st: State) -> str:
    store = RecordStore(task)
    return f"cycle={st['cycle']} round={st['round']} phase={st['phase']} substep={st['substep']} " \
           f"nodes={len(store.nodes())} compiled={len(store.compiled())}"
