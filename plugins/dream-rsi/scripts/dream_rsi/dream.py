"""Offline phase (paper §3 "Offline evaluation", "Policy improvement and selection"; SPEC S2/S7).

dreams/iter_t/
  v0/policy.py score.json replay/<world>.json beta_sweep.json policy_execution_traces.jsonl feedback.md
  v1/PROMPT.md  (rendered for the policy-development agent)  policy.py (its output)  ... evaluated like v0
  selection.json
"""
from __future__ import annotations

import json
import os
import shutil
import string

from .ast_gate import check_policy_source
from .config import Task
from .replay import replay_world
from .rollout import list_frozen_worlds, baseline_score, load_manifests, tree_path, PROMPTS_DIR
from .scoring import ReplayWeights, mean_or_none, pareto_reward
from .state import now_iso
from .tree import DiscoveryTree, atomic_write_json, read_json

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "templates")


def version_dir(task: Task, t: int, m: int) -> str:
    return os.path.join(task.dream_dir(t), f"v{m}")


def candidate_files(task: Task, t: int, m: int) -> list[str]:
    n = int(task["candidates_per_revision"])
    d = version_dir(task, t, m)
    if n <= 1:
        return [os.path.join(d, "policy.py")]
    return [os.path.join(d, f"candidate_{i + 1}.py") for i in range(n)]


def weights(task: Task) -> ReplayWeights:
    return ReplayWeights(float(task["beta1"]), float(task["beta2"]))


# ---- evaluation of one version ----------------------------------------------------------
def evaluate_version(task: Task, t: int, m, source: str, label: str, bump=None, vdir: str | None = None) -> dict:
    """Replay ``source`` over every frozen world (Eq. 1 at default config) plus the beta sweep."""
    vdir = vdir or version_dir(task, t, m)
    os.makedirs(os.path.join(vdir, "replay"), exist_ok=True)
    with open(os.path.join(vdir, "policy.py"), "w", encoding="utf-8") as f:
        f.write(source)
    problems = check_policy_source(source)
    worlds = list_frozen_worlds(task)
    base = baseline_score(task)
    w = weights(task)
    result = {"version": f"v{m}", "label": label, "iteration": t, "evaluated_at": now_iso(), "V": None,
              "per_world": [], "disqualified": None, "sweep": {}, "pareto": None, "worlds": len(worlds)}
    if problems:
        result["disqualified"] = "ast gate: " + "; ".join(problems)
        atomic_write_json(os.path.join(vdir, "score.json"), result)
        return result

    traces = []
    Vs = []
    for wd in worlds:
        tree = DiscoveryTree.load(tree_path(wd))
        r = replay_world(source, tree, task.workers, task.k2, base, task["policy_config"], w,
                         task["policy_limits"], task["directions"])
        if bump:
            bump("replay_cells", 1)
            bump("replay_reveals", int(r.get("revealed_n") or 0))
        atomic_write_json(os.path.join(vdir, "replay", os.path.basename(wd) + ".json"), r)
        pw = {"world": os.path.basename(wd), "status": r["status"], "V": r["V"], "best": r.get("best"),
              "had_selection_pressure": r.get("had_selection_pressure"), "pressure_rounds": r.get("pressure_rounds"),
              "had_width_pressure": r.get("had_width_pressure"), "width_pressure_rounds": r.get("width_pressure_rounds"),
              "had_stop_pressure": r.get("had_stop_pressure"), "had_choice_pressure": r.get("had_choice_pressure"),
              "world_best": tree.best(), "revealed": r.get("revealed_n"), "rounds": r.get("rounds"),
              "world_size": len(tree), "stop_reason": r.get("stop_reason"), "reason": r.get("reason"),
              "batches": r.get("batches", [])}
        result["per_world"].append(pw)
        Vs.append(r["V"])
        traces.append({"world": os.path.basename(wd), "beta": "default", "status": r["status"],
                       "trail": r.get("trail", [])})
        if r["status"] != "ok":
            result["disqualified"] = f"{os.path.basename(wd)}: {r.get('reason')}"
    if result["disqualified"] is None:
        result["V"] = mean_or_none(Vs)

    # beta sweep (B.2): diagnostic curve; also the alternative selection metric
    sweep = {}
    aucs_all, pen_all = [], []
    for beta in task["beta_sweep"]:
        rows = []
        for wd in worlds:
            tree = DiscoveryTree.load(tree_path(wd))
            cfg = {**task["policy_config"], "beta": float(beta)}
            r = replay_world(source, tree, task.workers, task.k2, base, cfg, w, task["policy_limits"], task["directions"])
            if bump:
                bump("replay_cells", 1)
                bump("replay_reveals", int(r.get("revealed_n") or 0))
            traces.append({"world": os.path.basename(wd), "beta": beta, "status": r["status"], "trail": r.get("trail", [])})
            if r["status"] != "ok":
                rows.append({"world": os.path.basename(wd), "status": r["status"], "reason": r.get("reason")})
                continue
            probes = r["revealed_n"]
            rows.append({"world": os.path.basename(wd), "status": "ok", "V": r["V"], "best": r["best"],
                         "probes": probes, "rounds": r["rounds"], "auc": r["auc"],
                         "eff_seq_rounds": r["eff_seq_rounds"],
                         "parallel_penalty": (r["eff_seq_rounds"] / max(1, probes)) if probes else 1.0})
        ok = [x for x in rows if x["status"] == "ok"]
        auc = sum(x["auc"] for x in ok) / len(ok) if ok else 0.0
        pen = sum(x["parallel_penalty"] for x in ok) / len(ok) if ok else 1.0
        sweep[str(beta)] = {"rows": rows, "auc": auc, "parallel_penalty": pen,
                            "reward": pareto_reward(auc, pen, float(task["pareto_lambda"])),
                            "mean_V": mean_or_none([x.get("V") for x in ok]) if len(ok) == len(rows) else None}
        if ok and len(ok) == len(rows):
            aucs_all.append(auc)
            pen_all.append(pen)
    result["sweep"] = sweep
    if aucs_all:
        auc_m = sum(aucs_all) / len(aucs_all)
        pen_m = sum(pen_all) / len(pen_all)
        result["pareto"] = {"auc": auc_m, "parallel_penalty": pen_m,
                            "reward": pareto_reward(auc_m, pen_m, float(task["pareto_lambda"]))}
    atomic_write_json(os.path.join(vdir, "beta_sweep.json"), {"beta_sweep": task["beta_sweep"], "sweep": sweep,
                                                             "pareto": result["pareto"]})
    with open(os.path.join(vdir, "policy_execution_traces.jsonl"), "w", encoding="utf-8") as f:
        for tr in traces:
            f.write(json.dumps(tr) + "\n")
    atomic_write_json(os.path.join(vdir, "score.json"), result)
    with open(os.path.join(vdir, "feedback.md"), "w", encoding="utf-8") as f:
        f.write(render_feedback(task, t, m, source, result, vdir))
    return result


# ---- feedback & prompt rendering --------------------------------------------------------
def _fmt(x, nd=4):
    if x is None:
        return "—"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def _pressure_cell(pw: dict) -> str:
    kinds = []
    if pw.get("had_selection_pressure"):
        kinds.append(f"branch ({pw.get('pressure_rounds')} rounds)")
    if pw.get("had_width_pressure"):
        kinds.append(f"width ({pw.get('width_pressure_rounds')} rounds)")
    if pw.get("had_stop_pressure"):
        kinds.append("stop")
    return ", ".join(kinds) if kinds else "none: every batch was forced"


def render_feedback(task: Task, t: int, m, source: str, result: dict, vdir: str | None = None) -> str:
    lines = [f"# Version v{m} ({result.get('label')}) — replay feedback", ""]
    if result.get("disqualified"):
        lines += [f"**DISQUALIFIED**: {result['disqualified']}", ""]
    lines += [f"Mean replay score V = **{_fmt(result.get('V'))}** over {result.get('worlds')} world(s) "
              f"(Eq. 1, beta1={task['beta1']}, beta2={task['beta2']}, W={task.workers}, K2={task.k2}).", ""]
    if result.get("pareto"):
        p = result["pareto"]
        lines += [f"Beta sweep: pareto.auc={_fmt(p['auc'])}, parallel_penalty={_fmt(p['parallel_penalty'])}, "
                  f"pareto.reward={_fmt(p['reward'])} (lambda={task['pareto_lambda']}).", ""]
    lines += ["## Per-world outcome", "", "| world | V | best found | world best | probes/size | rounds | stop | batches | selection pressure |",
              "|---|---|---|---|---|---|---|---|---|"]
    for pw in result.get("per_world", []):
        lines.append(f"| {pw['world']} | {_fmt(pw['V'])} | {_fmt(pw['best'])} | {_fmt(pw['world_best'])} | "
                     f"{pw.get('revealed')}/{pw.get('world_size')} | {pw.get('rounds')} | {pw.get('stop_reason') or pw.get('reason')} | "
                     f"{' → '.join(str(len(b)) for b in pw.get('batches', []))} | "
                     f"{_pressure_cell(pw)} |")
    lines.append("")
    if result.get("sweep"):
        lines += ["## Beta sweep (default-config replay uses the module's baked-in beta)", "",
                  "| beta | mean V | auc | parallel_penalty | reward |", "|---|---|---|---|---|"]
        for b, s in result["sweep"].items():
            lines.append(f"| {b} | {_fmt(s.get('mean_V'))} | {_fmt(s['auc'])} | {_fmt(s['parallel_penalty'])} | {_fmt(s['reward'])} |")
        lines.append("")
    # trajectories (default beta) — prefix state → batch → revealed
    lines += ["## Decision trace per world (default beta)", ""]
    vdir = vdir or version_dir(task, t, m)
    for pw in result.get("per_world", []):
        r = read_json(os.path.join(vdir, "replay", pw["world"] + ".json")) or {}
        lines.append(f"### {pw['world']}")
        tree = DiscoveryTree.load(tree_path(os.path.join(task.runs_dir(), pw["world"])))
        for rd in r.get("trail", []):
            revealed = []
            for cid in rd.get("revealed", []):
                n = tree.get(cid)
                revealed.append(f"{cid}={_fmt(n.score)}{'' if n.fail_class == 'ok' else '[' + n.fail_class + ']'}" if n else cid)
            lines.append(f"- round {rd['round']}: batch {rd['batch']} → revealed {revealed or 'nothing'}; best after {_fmt(rd.get('best_after'))}")
        if not r.get("trail"):
            lines.append(f"- (no rounds; status={r.get('status')} {r.get('reason') or ''})")
        lines.append("")
    from . import ext
    for spec, res, err in ext.call(task, "feedback", t, m, result, vdir):
        if isinstance(res, str) and res.strip():
            lines += [res.rstrip(), ""]
    lines += ["## Source of this version", "", "```python", source.rstrip(), "```", ""]
    return "\n".join(lines)


def render_developer_prompt(task: Task, t: int, m_next: int, feedback_versions: list[int], rejected: list[dict]) -> str:
    with open(os.path.join(PROMPTS_DIR, "policy_development.md"), "r", encoding="utf-8") as f:
        tmpl = string.Template(f.read())
    parts = []
    # self-discovered (iter3 b01a00/b01a01): only the latest version is inlined in full; earlier versions of this
    # cycle collapse to one-line digests (the template already points the developer at $history_dir/v*/).
    digests = []
    for i, m in enumerate(feedback_versions):
        vdir = version_dir(task, t, m)
        if i == len(feedback_versions) - 1:
            fb = os.path.join(vdir, "feedback.md")
            if os.path.isfile(fb):
                with open(fb, "r", encoding="utf-8") as f:
                    parts.append(f.read())
        else:
            sc = read_json(os.path.join(vdir, "score.json")) or {}
            p = sc.get("pareto")
            reward = p.get("reward") if isinstance(p, dict) else p
            digests.append(f"- v{m} ({sc.get('label', '')}): V={_fmt(sc.get('V'))} pareto.reward={_fmt(reward)} "
                           f"disqualified={sc.get('disqualified') or 'no'} — full feedback, trace and source in `{vdir}/`")
    if digests:
        parts.insert(0, "## Earlier versions of this dreaming round (digests)\n\n" + "\n".join(digests))
    # live history
    hist = load_manifests(task)
    if hist:
        parts.append("## Live cycle history (prefix-safe manifests)\n\n" + "\n".join(
            f"- iter {h['iteration']}: best={_fmt(h.get('best_score'))} baseline={_fmt(h.get('baseline_score'))} "
            f"probes={h.get('probes')} rounds={h.get('rounds')} agent_calls={h.get('agent_calls')} "
            f"planned={h.get('planned_grid')} effective={h.get('effective_grid')} beta={h.get('beta')}" for h in hist))
    if rejected:
        parts.append("## Output of yours that was refused, and why — do not repeat it\n\n" + "\n".join(
            f"- {r['file']}: {r['reason']}" for r in rejected))
    outputs = candidate_files(task, t, m_next)
    method_file = outputs[0] if len(outputs) == 1 else " (one of) " + ", ".join(outputs)
    lessons_file = os.path.join(version_dir(task, t, m_next), "lessons.json") if len(outputs) == 1 else \
        " (one of) " + ", ".join(os.path.join(os.path.dirname(o), "lessons.json") for o in outputs)
    from . import memory as M
    from . import workers as W
    from .state import log_event
    dev_harness = W.resolve_developer_worker(task["agent"])
    recall = M.render_recall_section(task, M.build_recall_query(task, "exploration policy development"),
                                     harness=dev_harness,
                                     warn=lambda msg: log_event(task.log_file(), "memory_warning", message=msg))
    return tmpl.safe_substitute(
        method_file=method_file, history_dir=task.dream_dir(t), trace_pool=task.runs_dir(),
        baseline_policy=os.path.join(TEMPLATES_DIR, "policy_baseline.py"),
        beta1=task["beta1"], beta2=task["beta2"], pareto_lambda=task["pareto_lambda"],
        beta_sweep=task["beta_sweep"], wall_sec=task["policy_limits"]["wall_sec"],
        feedback="\n\n".join(parts) or "(no feedback yet)", memory_recall=recall, lessons_file=lessons_file,
    )


# ---- phase driver ------------------------------------------------------------------------
def dream_state_path(task: Task, t: int) -> str:
    return os.path.join(task.dream_dir(t), "dream_state.json")


def start_dream(task: Task, t: int, bump=None, log=None) -> dict:
    ddir = task.dream_dir(t)
    ds = read_json(dream_state_path(task, t))
    if ds:
        return ds
    os.makedirs(ddir, exist_ok=True)
    with open(task.policy_file(), "r", encoding="utf-8") as f:
        src = f.read()
    res = evaluate_version(task, t, 0, src, "incumbent", bump)
    ds = {"iteration": t, "versions": [{"m": 0, "label": "incumbent", "V": res["V"], "disqualified": res["disqualified"],
                                       "pareto": (res.get("pareto") or {}).get("reward")}],
          "awaiting": None, "rejected": [], "status": "running", "started_at": now_iso()}
    atomic_write_json(dream_state_path(task, t), ds)
    if log:
        log("dream_started", iteration=t, V0=res["V"], disqualified=res["disqualified"])
    return ds


def prepare_revision(task: Task, t: int, m_next: int) -> dict:
    """Render the developer prompt for version m_next; mark awaiting."""
    ds = read_json(dream_state_path(task, t))
    vdir = version_dir(task, t, m_next)
    os.makedirs(vdir, exist_ok=True)
    prompt_file = os.path.join(vdir, "PROMPT.md")
    if not os.path.isfile(prompt_file):
        prev = [v["m"] for v in ds["versions"]]
        prompt = render_developer_prompt(task, t, m_next, prev, ds.get("rejected", []))
        with open(prompt_file, "w", encoding="utf-8") as f:
            f.write(prompt)
    ds["awaiting"] = m_next
    atomic_write_json(dream_state_path(task, t), ds)
    return {"version": f"v{m_next}", "prompt_file": prompt_file, "output_files": candidate_files(task, t, m_next),
            "worlds": [os.path.basename(w) for w in list_frozen_worlds(task)]}


def accept_revision(task: Task, t: int, m: int, bump=None, log=None) -> dict:
    """Gate + evaluate the candidate file(s) for version m; best candidate becomes v{m}."""
    ds = read_json(dream_state_path(task, t))
    files = [p for p in candidate_files(task, t, m) if os.path.isfile(p)]
    if not files:
        raise FileNotFoundError(f"no candidate written for v{m}")
    best = None
    for i, p in enumerate(files):
        with open(p, "r", encoding="utf-8") as f:
            src = f.read()
        label = f"developer m={m}" + (f" candidate {i + 1}" if len(files) > 1 else "")
        from . import ext
        screen_notes, screen_reject = [], False
        for spec, sres, err in ext.call(task, "candidate_screeners", t, m, src):
            if isinstance(sres, dict):
                screen_notes += list(sres.get("notes") or [])
                screen_reject = screen_reject or bool(sres.get("reject"))
        if screen_reject:
            vdir = version_dir(task, t, m) if len(files) == 1 else os.path.join(version_dir(task, t, m), f"candidate_{i + 1}")
            os.makedirs(vdir, exist_ok=True)
            with open(os.path.join(vdir, "policy.py"), "w", encoding="utf-8") as f:
                f.write(src)
            res = {"version": f"v{m}", "label": label, "iteration": t, "evaluated_at": now_iso(), "V": None,
                   "per_world": [], "disqualified": "candidate screener: " + "; ".join(screen_notes), "sweep": {},
                   "pareto": None, "worlds": 0}
            atomic_write_json(os.path.join(vdir, "score.json"), res)
            if best is None or _better(res, best[1], task):
                best = (p, res, src)
            ds.setdefault("rejected", []).append({"file": p, "reason": res["disqualified"], "version": f"v{m}"})
            continue
        if len(files) > 1:
            cdir = os.path.join(version_dir(task, t, m), f"candidate_{i + 1}")
            res = evaluate_version(task, t, m, src, label, bump, vdir=cdir)
        else:
            res = evaluate_version(task, t, m, src, label, bump)
        if screen_notes:
            res["screen_notes"] = screen_notes
            atomic_write_json(os.path.join(version_dir(task, t, m) if len(files) == 1 else os.path.join(version_dir(task, t, m), f"candidate_{i + 1}"), "score.json"), res)
        if res.get("disqualified"):
            ds.setdefault("rejected", []).append({"file": p, "reason": res["disqualified"], "version": f"v{m}"})
        if best is None or _better(res, best[1], task):
            best = (p, res, src)
    p, res, src = best
    if len(files) > 1:
        res = evaluate_version(task, t, m, src, res["label"], bump)   # canonical v{m} record
    ds["versions"].append({"m": m, "label": res["label"], "V": res["V"], "disqualified": res["disqualified"],
                           "pareto": (res.get("pareto") or {}).get("reward")})
    ds["awaiting"] = None
    atomic_write_json(dream_state_path(task, t), ds)
    if bump:
        bump("developer_calls", len(files))
    if log:
        from . import workers as W
        log("revision_accepted", iteration=t, version=f"v{m}", V=res["V"], disqualified=res["disqualified"],
            harness=W.resolve_developer_worker(task["agent"]))
    return res


def _metric(res: dict, task: Task):
    if res.get("disqualified"):
        return None
    if task["selection"].get("metric") == "pareto" and res.get("pareto"):
        return res["pareto"]["reward"]
    return res.get("V")


def _better(a: dict, b: dict, task: Task) -> bool:
    ma, mb = _metric(a, task), _metric(b, task)
    if ma is None:
        return False
    if mb is None:
        return True
    return ma > mb


def _contention(task: Task, t: int, winner_m: int, scored: list) -> dict:
    sc = read_json(os.path.join(version_dir(task, t, winner_m), "score.json")) or {}
    pw = sc.get("per_world", [])

    def choice(w):
        c = w.get("had_choice_pressure")
        return bool(w.get("had_selection_pressure")) if c is None else bool(c)   # pre-1.3 score files

    n_pressure = sum(1 for w in pw if choice(w))
    return {"worlds": len(pw), "measured_on": f"v{winner_m}", "worlds_with_selection_pressure": n_pressure,
            "pressure_breakdown": {"branch": sum(1 for w in pw if w.get("had_selection_pressure")),
                                   "width": sum(1 for w in pw if w.get("had_width_pressure")),
                                   "stop": sum(1 for w in pw if w.get("had_stop_pressure"))},
            "evidence_free": n_pressure == 0 and len(scored) > 1}


def select(task: Task, t: int, log=None) -> dict:
    """argmax over evaluated versions; ties keep the incumbent (lowest m). Deploy the winner."""
    ds = read_json(dream_state_path(task, t))
    metric = task["selection"].get("metric", "eq1")
    scored = []
    for v in ds["versions"]:
        if v.get("disqualified"):
            continue
        val = v.get("pareto") if metric == "pareto" else v.get("V")
        if val is None:
            continue
        scored.append((v["m"], val))
    if not scored:
        winner_m, winner_val, note = 0, None, "no version scored; incumbent retained"
    else:
        best_val = max(val for _, val in scored)
        winner_m = min(m for m, val in scored if val == best_val)
        winner_val = best_val
        inc = next((val for m, val in scored if m == 0), None)
        note = ("retained the incumbent v0" if winner_m == 0 else
                f"selected v{winner_m} in place of the incumbent v0" +
                (f": beats V^0={inc:.4f} by {best_val - inc:+.4f}" if inc is not None else ""))
    # contention (self-discovered: iter2 b00a00, iter3 b00a00, iter4 b00a00): the *winner's* own replay must have
    # exercised a real choice (branch, width or stop) in at least one world, whether it is the incumbent or a
    # promoted challenger; otherwise the result is evidence-free.
    contention = _contention(task, t, winner_m, scored)
    if contention["evidence_free"] and winner_m != 0:
        if bool(task["selection"].get("require_pressure_to_promote", False)):
            contention["promotion_blocked"] = {"blocked_version": f"v{winner_m}", "value": winner_val}
            note += f" [promotion blocked: v{winner_m} showed no choice pressure in any world; incumbent retained]"
            winner_m, winner_val = 0, next((val for m, val in scored if m == 0), None)
        else:
            contention["retest_recommended"] = [f"v{winner_m}"]
            note += " [no choice pressure in any world: this promotion is evidence-free]"
    elif contention["evidence_free"]:
        contention["retest_recommended"] = [f"v{m}" for m, _ in scored if m != 0]
        note += " [no selection pressure in any world: tie is evidence-free; candidates recorded for retest]"
    contention["evidence_free_tie"] = contention["evidence_free"] and winner_m == 0
    contention["promoted_challenger"] = winner_m != 0
    src_path = os.path.join(version_dir(task, t, winner_m), "policy.py")
    with open(src_path, "r", encoding="utf-8") as f:
        src = f.read()
    hist_dir = os.path.join(task.policies_dir(), "history")
    os.makedirs(hist_dir, exist_ok=True)
    for v in ds["versions"]:
        p = os.path.join(version_dir(task, t, v["m"]), "policy.py")
        if os.path.isfile(p):
            shutil.copy2(p, os.path.join(hist_dir, f"iter_{t:04d}_v{v['m']}.py"))
    with open(task.policy_file(), "w", encoding="utf-8") as f:
        f.write(src)
    label = f"iter{t}-v{winner_m}"
    atomic_write_json(os.path.join(task.policies_dir(), "current.json"),
                      {"label": label, "iteration": t, "version": f"v{winner_m}", "metric": metric,
                       "value": winner_val, "selected_at": now_iso()})
    sel = {"iteration": t, "metric": metric, "winner": f"v{winner_m}", "value": winner_val, "note": note,
           "contention": contention, "versions": ds["versions"], "selected_at": now_iso()}
    atomic_write_json(os.path.join(task.dream_dir(t), "selection.json"), sel)
    ds["status"] = "selected"
    atomic_write_json(dream_state_path(task, t), ds)
    if log:
        log("policy_selected", iteration=t, winner=f"v{winner_m}", value=winner_val, note=note)
    return sel
