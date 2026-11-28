"""Status and report rendering."""
from __future__ import annotations

import os

from .config import Task
from .rollout import list_frozen_worlds, manifest_path, rstate_path, pending_path, tree_path
from .state import State
from .tree import DiscoveryTree, read_json


def _f(x, nd=4):
    return "—" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def brief(task: Task, st: State) -> str:
    t = st["iteration"]
    parts = [f"Dream-RSI run '{task['name']}' at {task.root}: iteration {t}/{st['target_iterations']} "
             f"(completed {st['completed_iterations']}), phase={st['phase']} substep={st.get('substep') or '-'}."]
    it_dir = task.iteration_dir(t)
    rs = read_json(rstate_path(it_dir))
    if rs:
        tree = DiscoveryTree.load(tree_path(it_dir)) if os.path.isfile(tree_path(it_dir)) else None
        parts.append(f"Rollout: {rs['rounds']}/{task.k1} rounds, {len(tree) if tree else 0} nodes, "
                     f"best={_f(tree.best() if tree else None)}, status={rs['status']}.")
        p = read_json(pending_path(it_dir))
        if p:
            parts.append(f"Pending batch round {p['round']}: {p['cells']}.")
            from .rollout import evaluation_status
            es = evaluation_status(task, t)
            if es["running"]:
                parts.append(f"Evaluation running (pid {es['pid']}): {es['done']}/{es['total']} scored, in progress {es['in_progress']}.")
            elif es["remaining"] and es["remaining"] < es["total"]:
                parts.append(f"Evaluation: {es['done']}/{es['total']} scored, {es['remaining']} remaining.")
    ds = read_json(os.path.join(task.dream_dir(t), "dream_state.json"))
    if ds:
        vs = ", ".join(f"v{v['m']}={_f(v['V'])}" + ("(DQ)" if v.get("disqualified") else "") for v in ds["versions"])
        parts.append(f"Dream: versions {vs}; awaiting={ds.get('awaiting')}; status={ds['status']}.")
    if st.get("last_error"):
        parts.append(f"Last error: {st['last_error']}")
    from . import memory as M
    mcfg = M.MemoryConfig.load(task)
    parts.append(f"Memory: Honcho workspace='{mcfg.workspace}' session='{mcfg.session_id()}'"
                 f"{' (dev workspace refused -> infra)' if mcfg.dev_refused else ''} "
                 f"(`dreamrsi memory check` for reachability).")
    parts.append("Next: run `dreamrsi step` and perform the action it returns.")
    return " ".join(parts)


def _jev_cost(task: Task) -> dict:
    """Aggregate `jev_call` events from log.jsonl (written by the dream-rsi-jev variant; absent otherwise)."""
    import json as _json
    agg: dict = {}
    try:
        with open(task.log_file(), "r", encoding="utf-8") as f:
            for line in f:
                try:
                    e = _json.loads(line)
                except _json.JSONDecodeError:
                    continue
                if e.get("event") != "jev_call":
                    continue
                a = agg.setdefault(e.get("feature", "unlabeled"), {"calls": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0.0})
                a["calls"] += 1
                a["cache_hits"] += 1 if e.get("cache_hit") else 0
                a["input_tokens"] += int(e.get("input_tokens") or 0)
                a["output_tokens"] += int(e.get("output_tokens") or 0)
                a["latency_ms"] += float(e.get("latency_ms") or 0)
    except OSError:
        pass
    return agg


def _harness_summary(task: Task) -> dict:
    """Contribution record (DiscoveryRSI, arXiv:2610.23839 — 1.5.0): per-harness attempts/valid
    rate/best/mean score, aggregated over every frozen world plus the live (in-progress) iteration
    if one exists, so credit is attributable to the history that produced it."""
    agg: dict = {}
    dirs = list(list_frozen_worlds(task))
    state = read_json(task.state_file()) or {}
    live = task.iteration_dir(state.get("iteration", 1)) if state else None
    if live and live not in dirs and os.path.isfile(tree_path(live)):
        dirs.append(live)
    for wd in dirs:
        tree = DiscoveryTree.load(tree_path(wd))
        for node in tree.nodes():
            a = agg.setdefault(node.harness, {"attempts": 0, "valid": 0, "best": None, "scores": []})
            a["attempts"] += 1
            a["valid"] += 1 if node.valid else 0
            if node.score is not None:
                a["scores"].append(node.score)
                a["best"] = node.score if a["best"] is None else max(a["best"], node.score)
    return agg


def report_markdown(task: Task, st: State) -> str:
    lines = [f"# Dream-RSI report — {task['name']}", "",
             f"Iterations completed: {st['completed_iterations']} / target {st['target_iterations']} · phase: {st['phase']}", ""]
    cost = st.get("cost", {})
    lines += ["## Cost split", "",
              f"- online discovery-agent calls: **{cost.get('agent_calls', 0)}**",
              f"- policy-development agent calls: **{cost.get('developer_calls', 0)}**",
              f"- replay cells (policy × world × beta): {cost.get('replay_cells', 0)}, revealing {cost.get('replay_reveals', 0)} recorded nodes (zero agent calls)",
              ""]
    jev = _jev_cost(task)
    if jev:
        lines += ["## Evaluator (Jev) cost", "", "| feature | calls | cache hits | input tokens | output tokens | mean latency ms |",
                  "|---|---|---|---|---|---|"]
        for feat, a in sorted(jev.items()):
            lines.append(f"| {feat} | {a['calls']} | {a['cache_hits']} | {a['input_tokens']} | {a['output_tokens']} | {a['latency_ms'] / max(1, a['calls']):.0f} |")
        lines.append("")
    lines += ["## Iterations", "", "| iter | policy | grid planned → effective | probes | rounds | best | baseline | agent calls | stop |",
              "|---|---|---|---|---|---|---|---|---|"]
    for wd in list_frozen_worlds(task):
        m = read_json(manifest_path(wd)) or {}
        pg, eg = m.get("planned_grid", {}), m.get("effective_grid", {})
        lines.append(f"| {m.get('iteration')} | {m.get('policy_version')} | {pg.get('branch_count')}×{pg.get('refine_count')} → "
                     f"{eg.get('branch_count')}×{eg.get('refine_count')} | {m.get('probes')} | {m.get('rounds')} | "
                     f"{_f(m.get('best_score'))} | {_f(m.get('baseline_score'))} | {m.get('agent_calls')} | {m.get('stop_reason')} |")
    lines.append("")
    lines += ["## Selection per dreaming round", ""]
    if os.path.isdir(task.dreams_dir()):
        for name in sorted(os.listdir(task.dreams_dir())):
            sel = read_json(os.path.join(task.dreams_dir(), name, "selection.json"))
            if not sel:
                continue
            vs = ", ".join(f"v{v['m']}={_f(v['V'])}" + ("(DQ)" if v.get("disqualified") else "") for v in sel["versions"])
            lines.append(f"- {name}: **{sel['winner']}** ({sel['metric']}={_f(sel['value'])}) — {sel['note']}; versions: {vs}")
    lines.append("")
    best_overall = None
    for wd in list_frozen_worlds(task):
        b = read_json(os.path.join(wd, "best", "best.json"))
        if b and (best_overall is None or (b["score"] is not None and b["score"] > best_overall[1]["score"])):
            best_overall = (wd, b)
    if best_overall:
        lines += ["## Best artifact", "", f"- {best_overall[0]}/best/ — cell {best_overall[1]['cell']}, "
                  f"score {_f(best_overall[1]['score'])} (raw {_f(best_overall[1]['raw_score'])})", ""]
    lines += ["## Current policy", "", f"- {task.policy_file()}",
              f"- {read_json(os.path.join(task.policies_dir(), 'current.json')) or {'label': 'baseline'}}", ""]
    harness_agg = _harness_summary(task)
    if len(harness_agg) > 1 or (harness_agg and "claude" not in harness_agg):
        # only worth a table once more than one harness has actually run (mixed pool, 1.5.0)
        lines += ["## Per-harness summary", "", "| harness | attempts | valid rate | best score | mean score |",
                  "|---|---|---|---|---|"]
        for h, a in sorted(harness_agg.items()):
            valid_rate = a["valid"] / a["attempts"] if a["attempts"] else 0.0
            mean = sum(a["scores"]) / len(a["scores"]) if a["scores"] else None
            lines.append(f"| {h} | {a['attempts']} | {valid_rate:.0%} | {_f(a['best'])} | {_f(mean)} |")
        lines.append("")
    from . import memory as M
    mcfg = M.MemoryConfig.load(task)
    lines += ["## Memory", "", f"- Honcho workspace: `{mcfg.workspace}`" +
              (" (dev workspace refused -> infra)" if mcfg.dev_refused else ""),
              f"- Honcho session: `{mcfg.session_id()}`",
              "- Run `dreamrsi memory check` for reachability and the resolved LLM Wiki project.", ""]
    return "\n".join(lines)
