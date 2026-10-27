"""Harness replay and rediscovery (paper Section 3.4-3.5, Appendix A.4).

The "harness" (psi) here is a **versioned role-prompt set**: a copy of ``prompts/role_*.md`` under
``.discovery-rsi/harness/v<NNN>/``. This deliberately reuses Dream-RSI's own versioning idiom
(``dreams/iter_t/v0..v{M-1}`` incumbent-vs-candidates, tie goes to incumbent, lineage kept) rather
than inventing a parallel mechanism -- a role-prompt set is, from the loop's point of view, just
another artifact that gets diagnosed, revised by an agent, and accepted only if it does not
regress a matched development evaluation. v000 (the prompts shipped with this plugin) is always
the first incumbent.

Diagnosis (:func:`diagnose`) is pure Python over this run's own linked records -- no agent call --
and looks for the paper's four named failure modes using the signals we actually record:

* **repeated exploration**  -- duplicate hypotheses suppressed by credit's dedup (records.py).
* **failed tool use / lost artifacts** -- ``role_output_invalid`` log events (a role's structured
  JSON output file was missing or failed schema validation).
* **premature closure** -- rounds that produced fewer directions/hypotheses than configured
  (``fanout``), i.e. the Lead or Generation/Evolution stopped short of the budget.

Proposing a fix (:func:`propose`) *is* an agent call (role ``harness_editor``); the CLI only
renders its prompt and, once the agent's structured output exists, applies the patches
(:func:`apply_patches`) to produce a new versioned prompt set -- never editing the incumbent in
place (paper: "the incumbent remains eligible"). ``replace_section`` patches match a role's
heading as a *whole line* (``^## <section>$``), not a substring -- ``role_critique.md``'s
``## Hypothesis A``/``## Hypothesis B`` headings would otherwise both match a patch targeting
"Hypothesis" and destroy one of them (2026-10-26 review, Blocker 2). ``apply_patches`` also runs a
template-integrity guard after patching: every ``$placeholder`` the role's incumbent template
references must still be present in the patched text, else the whole candidate is rejected
(deleted, never created as a harness version) before it ever reaches dev-eval, with the reason
recorded in ``harness/lineage.json``.

Acceptance (:func:`accept`) runs a **matched development evaluation**: the given ``run_research``
callback (injected, not imported, to avoid a cycle with ``state.py``) is invoked once for the
incumbent and once for the candidate, same dev questions, same small budget, in separate isolated
sub-run directories, and :func:`evaluate_metrics` scores each from its own linked records via the
same pure-Python credit math used on the main run. Candidate wins only if it does not regress the
primary metric by more than ``min_improvement`` (tie -> incumbent; paper Eq. 5-6: "Quick runs and
supported replay diagnose problems and screen changes; matched development evaluation determines
acceptance ... The incumbent remains eligible.").
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field

from dream_rsi.tree import atomic_write_json, read_json
from dream_rsi.state import now_iso

from . import roles as R
from . import memory as M
from .records import RecordStore
from . import credit as C

INCUMBENT_VERSION = 0


class HarnessError(ValueError):
    pass


def incumbent_prompts_dir() -> str:
    return R.PROMPTS_DIR


def harness_dir(task, v: int) -> str:
    return task.harness_version_dir(v)


def current_version(task) -> int:
    meta = read_json(task.path("harness", "current.json")) or {"version": INCUMBENT_VERSION}
    return int(meta["version"])


def current_prompts_dir(task) -> str:
    v = current_version(task)
    if v == INCUMBENT_VERSION:
        return incumbent_prompts_dir()
    return harness_dir(task, v)


def _next_unused_version(task) -> int:
    """The lowest version number above every version already *attempted* (lineage entry or
    on-disk ``harness/v<NNN>/`` directory), not merely ``current_version(task) + 1``.

    ``current.json`` only moves forward when a candidate is *accepted* (:func:`accept`); a
    candidate that loses the matched dev-eval (or ties) leaves the incumbent in place in
    ``current.json`` while its directory and ``lineage.json`` entry remain on disk (the paper
    keeps parents and earlier designs -- rejected candidates are not overwritten). Deriving the
    next version from ``current_version() + 1`` therefore recomputes an already-used number on
    the next replay cycle and collides with that surviving directory
    (``HarnessError: harness v001 already exists``, seen in a live run whose cycle 0 candidate
    v001 tied the incumbent and was rejected, then cycle 1 tried to create v001 again). Dream-RSI's
    own policy versioning (``dream.py``'s ``ds["versions"]``) avoids this by recording every
    attempted ``m``, accepted or not, and basing the next one on that whole list -- mirrored here
    via ``lineage.json`` (plus a directory scan as a belt-and-suspenders check) instead of the
    single current-version pointer."""
    used = {INCUMBENT_VERSION}
    lineage = read_json(task.path("harness", "lineage.json")) or {}
    for key in lineage:
        m = re.match(r"^v(\d+)$", key)
        if m:
            used.add(int(m.group(1)))
    harness_root = task.path("harness")
    if os.path.isdir(harness_root):
        for name in os.listdir(harness_root):
            m = re.match(r"^v(\d+)$", name)
            if m and os.path.isdir(os.path.join(harness_root, name)):
                used.add(int(m.group(1)))
    return max(used) + 1


def ensure_v0_recorded(task) -> None:
    v0 = harness_dir(task, INCUMBENT_VERSION)
    if not os.path.isdir(v0):
        shutil.copytree(incumbent_prompts_dir(), v0)
        atomic_write_json(task.path("harness", "lineage.json"),
                          {"v000": {"parent": None, "created_at": now_iso(), "note": "shipped incumbent"}})
    if not os.path.isfile(task.path("harness", "current.json")):
        atomic_write_json(task.path("harness", "current.json"), {"version": INCUMBENT_VERSION})


# ------------------------------------------------------------------ diagnosis
@dataclass
class Diagnosis:
    repeated_exploration: int = 0
    failed_role_output: dict = field(default_factory=dict)   # role -> count
    premature_closure_rounds: int = 0
    total_rounds: int = 0
    summary: str = ""

    def to_dict(self) -> dict:
        return {"repeated_exploration": self.repeated_exploration, "failed_role_output": self.failed_role_output,
                "premature_closure_rounds": self.premature_closure_rounds, "total_rounds": self.total_rounds,
                "summary": self.summary}


def diagnose(task, store: RecordStore, log_events: list[dict]) -> Diagnosis:
    nodes = store.nodes()
    dups = C._suppress_duplicates(nodes)
    failed: dict[str, int] = {}
    rounds_seen: dict[tuple, int] = {}
    premature = 0
    for ev in log_events:
        if ev.get("event") == "role_output_invalid":
            failed[ev.get("role", "?")] = failed.get(ev.get("role", "?"), 0) + 1
        if ev.get("event") == "round_recorded":
            key = (ev.get("cycle"), ev.get("round"))
            produced = int(ev.get("hypotheses_produced", 0))
            expected = int(ev.get("fanout", 0))
            rounds_seen[key] = 1
            if expected and produced < expected:
                premature += 1
    bits = []
    if dups:
        bits.append(f"{len(dups)} duplicate hypothesis(es) suppressed (repeated exploration)")
    if failed:
        bits.append("failed/invalid role outputs: " + ", ".join(f"{k}={v}" for k, v in sorted(failed.items())))
    if premature:
        bits.append(f"{premature} round(s) produced fewer hypotheses than the configured fanout (premature closure)")
    summary = "; ".join(bits) if bits else "no failure signals recorded (nothing to diagnose)"
    return Diagnosis(len(dups), failed, premature, len(rounds_seen), summary)


# ------------------------------------------------------------------ propose (agent) + apply
def render_editor_prompt(task, diagnosis: Diagnosis, output_file: str, warn=None, harness: str | None = None) -> str:
    v = current_version(task)
    pdir = current_prompts_dir(task)
    excerpt_parts = []
    for role in R.ROLES:
        p = os.path.join(pdir, f"role_{role}.md")
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                excerpt_parts.append(f"### role_{role}.md\n" + f.read()[:800])
    recall = M.render_recall_section(task, "harness_editor", M.build_recall_query(task, diagnosis.summary),
                                     warn, harness=harness)
    return R.render("harness_editor", {
        "diagnosis_summary": diagnosis.summary,
        "incumbent_version": f"v{v:03d}",
        "memory_recall": recall,
        "current_prompts_excerpt": "\n\n".join(excerpt_parts)[:6000],
        "output_file": output_file,
    })


_PLACEHOLDER_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def _placeholders(text: str) -> set[str]:
    """``string.Template``-style ``$name`` tokens referenced in a role prompt."""
    return set(_PLACEHOLDER_RE.findall(text))


def _replace_section(text: str, section: str, new_text: str) -> str:
    """Replace the body of a ``## <section>`` heading matched as a *whole line*
    (``^## <section>[ \\t]*$``), up to the next ``^## `` heading or end of file -- never a
    substring match, so a patch targeting "Hypothesis" cannot touch "## Hypothesis A" / "##
    Hypothesis B" (2026-10-26 review, Blocker 2). Falls back to appending when the heading isn't
    found as a whole line (including when it only exists as a longer heading's prefix)."""
    heading_re = re.compile(rf"^## {re.escape(section)}[ \t]*$", re.M)
    m = heading_re.search(text)
    if not m:
        return text.rstrip() + "\n\n" + new_text + "\n"
    after_heading = text[m.end():]
    next_heading = re.search(r"^## ", after_heading, re.M)
    remainder = after_heading[next_heading.start():] if next_heading else ""
    return text[:m.end()] + "\n" + new_text + "\n" + remainder


def apply_patches(task, patches_doc: dict) -> int | None:
    """Create the next harness version from the incumbent + the harness_editor's patches. Returns
    the new version number, or ``None`` if the template-integrity guard rejected the candidate
    (deleted before ever being created; the rejection and its reason are still recorded in
    ``harness/lineage.json`` so the attempt is auditable)."""
    ensure_v0_recorded(task)
    base_v = current_version(task)
    next_v = _next_unused_version(task)
    src = current_prompts_dir(task)
    dst = harness_dir(task, next_v)
    if os.path.isdir(dst):
        raise HarnessError(f"harness v{next_v:03d} already exists")
    required_by_role: dict[str, set] = {}
    for role in R.ROLES:
        p = os.path.join(src, f"role_{role}.md")
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                required_by_role[role] = _placeholders(f.read())
    shutil.copytree(src, dst)
    for patch in patches_doc.get("patches", []):
        role = patch.get("role")
        if role not in R.ROLES:
            continue
        path = os.path.join(dst, f"role_{role}.md")
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        mode = patch.get("mode", "append")
        new_text = patch.get("text", "")
        if mode == "append":
            text = text.rstrip() + "\n\n" + new_text + "\n"
        elif mode == "replace_section":
            text = _replace_section(text, patch.get("section", ""), new_text)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    violations = []
    for role, required in required_by_role.items():
        path = os.path.join(dst, f"role_{role}.md")
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            missing = required - _placeholders(f.read())
        if missing:
            violations.append(f"role_{role}.md missing placeholder(s): {sorted(missing)}")

    lineage = read_json(task.path("harness", "lineage.json")) or {}
    if violations:
        shutil.rmtree(dst, ignore_errors=True)
        lineage[f"v{next_v:03d}"] = {"parent": f"v{base_v:03d}", "created_at": now_iso(),
                                      "rationale": patches_doc.get("rationale", ""),
                                      "rejected": True, "reason": "template-integrity guard: " + "; ".join(violations)}
        atomic_write_json(task.path("harness", "lineage.json"), lineage)
        return None

    lineage[f"v{next_v:03d}"] = {"parent": f"v{base_v:03d}", "created_at": now_iso(),
                                  "rationale": patches_doc.get("rationale", "")}
    atomic_write_json(task.path("harness", "lineage.json"), lineage)
    return next_v


# ------------------------------------------------------------------ matched development evaluation
def evaluate_metrics(sub_task) -> dict:
    """Score a (small) completed research run from its own records, pure Python."""
    store = RecordStore(sub_task)
    nodes = store.nodes()
    cfg = sub_task["credit"]
    ledger = C.compute_ledger(store, cfg)
    weights = [w for nid, w in ledger.hypothesis_weights.items() if nid not in ledger.duplicates_suppressed]
    mean_w = sum(weights) / len(weights) if weights else 0.0
    families = {frozenset(store.local_family(nid)) for nid, w in ledger.hypothesis_weights.items() if w > 0}
    log_events = []
    log_path = sub_task.log_file()
    if os.path.isfile(log_path):
        import json as _json
        with open(log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    log_events.append(_json.loads(line))
    total_calls = sum(1 for e in log_events if e.get("event") in ("role_output_invalid", "role_output_recorded"))
    failures = sum(1 for e in log_events if e.get("event") == "role_output_invalid")
    failure_rate = (failures / total_calls) if total_calls else 0.0
    return {"mean_hypothesis_weight": mean_w, "distinct_contribution_families": len(families),
            "failure_rate": failure_rate, "node_count": len(nodes)}


def accept(task, candidate_version: int, run_research, log) -> dict:
    """Matched dev-eval acceptance (paper Eq. 5-6). ``run_research(prompts_dir, sub_root,
    questions, rounds) -> None`` runs a small, self-contained research cycle (headless workers)
    into ``sub_root`` and must not touch ``task``'s own records."""
    cfg = task["harness_replay"]
    dev_qs = task.dev_questions() or task.questions()[: cfg.get("dev_eval_questions", 2)]
    rounds = int(cfg.get("dev_eval_budget_rounds", 1))
    results = {}
    for label, v in (("incumbent", current_version(task)), ("candidate", candidate_version)):
        sub_root = task.path("harness", f"deveval_{label}_v{v:03d}")
        shutil.rmtree(sub_root, ignore_errors=True)
        prompts_dir = incumbent_prompts_dir() if v == INCUMBENT_VERSION else harness_dir(task, v)
        sub_task = run_research(prompts_dir, sub_root, dev_qs, rounds)
        results[label] = evaluate_metrics(sub_task)
    primary = cfg.get("metrics", ["mean_hypothesis_weight"])[0]
    incumbent_score = results["incumbent"].get(primary, 0.0)
    candidate_score = results["candidate"].get(primary, 0.0)
    min_improvement = float(cfg.get("min_improvement", 0.0))
    accepted = candidate_score > incumbent_score + min_improvement   # strict: ties -> incumbent
    if accepted:
        atomic_write_json(task.path("harness", "current.json"), {"version": candidate_version})
    verdict = {"accepted": accepted, "incumbent": results["incumbent"], "candidate": results["candidate"],
               "primary_metric": primary, "min_improvement": min_improvement,
               "decided_at": now_iso()}
    atomic_write_json(task.path("harness", f"acceptance_v{candidate_version:03d}.json"), verdict)
    log("harness_acceptance", candidate_version=candidate_version, accepted=accepted,
        incumbent_score=incumbent_score, candidate_score=candidate_score)
    return verdict
