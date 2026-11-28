"""Run directory discovery and task.json for the DiscoveryRSI loop (docs/DISCOVERY-RSI.md S2).

Mirrors ``dream_rsi.config`` deliberately: same ``Task``/``DEFAULTS``/``find_run_dir`` shape, a
sibling ``.discovery-rsi/`` run directory instead of ``.dream-rsi/``.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass

from dream_rsi.tree import read_json, atomic_write_json
from dream_rsi import workers as _W

RUN_DIRNAME = ".discovery-rsi"

# Default per-role model, per the user's routing: Antigravity CLI (agy) is the default worker and
# model for every research role. lead/critique/progress/compiler get the stronger reasoning tier;
# generation/evolution (higher fan-out, cheaper per-call) get the faster tier. Overridable per-task
# and via DREAMRSI_DEFAULT_WORKER.
DEFAULT_WORKER = os.environ.get("DREAMRSI_DEFAULT_WORKER", "agy")
_STRONG_MODEL = "gemini-4-argon-high"
_FAST_MODEL = "gemini-3.8-flash-high"

ROLES = ("lead", "generation", "evolution", "critique", "progress", "compiler")

DEFAULTS = {
    "name": "research",
    "question_file": "question.md",          # the research question(s); one per line, or a single question
    "dev_question_file": None,                # held-out development questions for harness-replay acceptance
    # Mixed worker pool (mirrors dream_rsi.workers 1.5.0+ exactly): "worker" is a single harness name,
    # a comma-separated (optionally weighted "name:weight") string, a list, or a weighted map; "engine"
    # gates pool *expansion* -- only "headless" actually spreads cells across harnesses (in-session
    # engines are always "claude", since the Agent tool can only spawn Claude subagents). engines.py's
    # run_headless() sets this to "headless" in-memory for the duration of a headless run; interactive
    # `discoveryrsi step` calls (driven from a Claude Code session) leave it at "subagents".
    "agent": {
        "engine": "subagents",
        "worker": DEFAULT_WORKER,
        "worker_timeout_sec": 3600,
        "worker_args": [],
        "command": None,                      # agent.command template when a pool member is "custom"
        "worker_models": {                    # agent.worker_models.<harness>.<role>, dream_rsi.workers.resolve_model
            "agy": {
                "lead": _STRONG_MODEL, "critique": _STRONG_MODEL, "progress": _STRONG_MODEL,
                "compiler": _STRONG_MODEL, "harness_editor": _STRONG_MODEL,
                "generation": _FAST_MODEL, "evolution": _FAST_MODEL,
            },
        },
    },
    "roles": {   # per-role max_turns, and a harness-agnostic fallback "model" (used when the
                 # assigned harness has no agent.worker_models entry for that role)
        "lead":       {"model": _STRONG_MODEL, "max_turns": 20},
        "generation": {"model": _FAST_MODEL,  "max_turns": 30},
        "evolution":  {"model": _FAST_MODEL,  "max_turns": 30},
        "critique":   {"model": _STRONG_MODEL, "max_turns": 15},
        "progress":   {"model": _STRONG_MODEL, "max_turns": 15},
        "compiler":   {"model": _STRONG_MODEL, "max_turns": 20},
        "harness_editor": {"model": _STRONG_MODEL, "max_turns": 20},
    },
    "rounds": 3,                 # Lead -> {Generation,Evolution} -> Critique -> Progress rounds per cycle
    "fanout": 3,                 # hypotheses (generate+evolve) proposed per round
    "critique_pairs": 3,         # blinded pairwise comparisons issued per round
    "max_cycles": 1,             # rediscovery cycles (Algorithm 1's K)
    "select_top_n": 3,           # hypotheses compiled into investigation packages per cycle
    "credit": {
        # Appendix B.6 allocation parameters (paper defaults, documented).
        "kappa": 2.0,            # conservative-rating factor (Eq. 14)
        "beta": 4.0,             # TrueSkill performance-noise scale (paper leaves beta/prior unspecified
                                  # outside this table; 4.0 is dream-rsi's documented PAPER-GAP default,
                                  # matching sigma0 below so a single decisive comparison is informative)
        "epsilon": 0.5,          # draw margin
        "sigma0": 8.3333,        # prior sigma (== sigma_ref, so a singleton's rho_unc == 0.5)
        "nu": 2.0,               # coverage damping constant (Eq. 16)
        "sigma_ref": 8.3333,     # uncertainty reference (Eq. 16)
        "q_min": 0.5, "q_max": 2.0,     # eligible outcome-weight interval (Eq. 17)
        "lambda_progress": 0.25,        # progress supplement (Eq. 17)
        "gamma_coordination": 0.2,      # Lead coordination-pool fraction (Eq. 18)
        "c_local": 2.0, "c_global": 2.0,  # local/global scientific-family budgets (Eq. 19-20)
        "w_max": 2.0,            # trajectory (history) credit cap (Eq. 3 / Table B.6)
        "positive_local_credit": 0.5,   # c_it, uniform positive token eligibility (Table B.6; cancels
                                          # in the per-history mean -- recorded for completeness/export)
    },
    "harness_replay": {
        "enabled": True,
        "dev_eval_questions": 2,       # matched development-evaluation question count per candidate
        "dev_eval_budget_rounds": 1,   # rounds per dev-eval research run (small, matched)
        "min_improvement": 0.0,       # candidate must score >= incumbent + min_improvement to be accepted
        "metrics": ["mean_hypothesis_weight", "distinct_contribution_families", "failure_rate"],
    },
    "compiler": {
        "task_spec_version": 1,
        "plugin": None,           # dotted path to a callable(hypothesis_dict) -> dict investigation package;
                                   # None uses the built-in generic JSON task-spec compiler
    },
    "memory": {
        "honcho": {
            "enabled": "auto", "base_url": None, "workspace": None,
            "user_peer": "user",
            # Harness-templated, mirroring dream_rsi.memory's "{harness}-dream-discovery" scheme
            # exactly (harness = the CLI harness running the call, i.e. task.json's "worker"):
            # peers become "<worker>-discovery-<role>", plus the shared "dream-rsi-pool" peer
            # dream_rsi itself uses for cross-harness recall (memory.py queries both).
            "peer_template": "{harness}-discovery-{role}",
            "orchestrator_peer": "dream-rsi-pool",
            "top_k": 5, "timeout_sec": 5,
        },
        "llm_wiki": {
            "enabled": "auto", "base_url": None, "project": None, "write_pages": True,
            "pages_dir": "wiki/discovery", "top_k": 5, "timeout_sec": 5,
        },
        "cognee": {"enabled": "auto"},   # end-of-run only (write_mode default "end_of_run"), never mid-run
        "recall": {"max_chars": 3500},
    },
}


class ConfigError(ValueError):
    pass


def find_run_dir(start: str | None = None) -> str | None:
    """``DISCOVERYRSI_ROOT`` > walk up from ``start``/cwd > ``$CLAUDE_PROJECT_DIR``."""
    env = os.environ.get("DISCOVERYRSI_ROOT")
    if env:
        return os.path.abspath(env)
    cur = os.path.abspath(start or os.getcwd())
    while True:
        cand = os.path.join(cur, RUN_DIRNAME)
        if os.path.isfile(os.path.join(cand, "task.json")):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    proj = os.environ.get("CLAUDE_PROJECT_DIR")
    if proj:
        cand = os.path.join(proj, RUN_DIRNAME)
        if os.path.isfile(os.path.join(cand, "task.json")):
            return cand
    return None


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Task:
    root: str          # .discovery-rsi directory
    data: dict

    @classmethod
    def load(cls, root: str) -> "Task":
        raw = read_json(os.path.join(root, "task.json"))
        if raw is None:
            raise ConfigError(f"no task.json in {root}")
        data = _merge(DEFAULTS, raw)
        t = cls(root=os.path.abspath(root), data=data)
        t.validate()
        return t

    def validate(self) -> None:
        d = self.data
        for k in ("rounds", "fanout", "critique_pairs", "max_cycles", "select_top_n"):
            if int(d[k]) < 1:
                raise ConfigError(f"{k} must be >= 1")
        if not os.path.isfile(self.path(d["question_file"])):
            raise ConfigError(f"question_file missing: {self.path(d['question_file'])}")
        allowed = set(_W.WORKERS) | {"mock"}
        for name in _W.pool_names(d["agent"]["worker"]):
            if name not in allowed:
                raise ConfigError(f"worker {name!r} not in {sorted(allowed)}")
        if d["agent"].get("engine") not in ("subagents", "headless"):
            raise ConfigError("agent.engine must be subagents|headless")
        for role in ROLES:
            if role not in d["roles"]:
                raise ConfigError(f"roles.{role} missing")

    def __getitem__(self, k):
        return self.data[k]

    def get(self, k, default=None):
        return self.data.get(k, default)

    def path(self, *parts) -> str:
        return os.path.join(self.root, *parts)

    @property
    def project_dir(self) -> str:
        return os.path.dirname(self.root)

    def role_model(self, role: str, harness: str | None = None) -> str | None:
        """``agent.worker_models.{harness}.{role}`` (``dream_rsi.workers.resolve_model``) first;
        falls back to ``roles.<role>.model`` (harness-agnostic default) when the assigned harness
        has no entry for this role (e.g. a harness other than the default ``agy``)."""
        h = harness or _W.pool_names(self.data["agent"]["worker"])[0]
        m = _W.resolve_model(self.data["agent"], h, role)
        return m or self.data["roles"][role].get("model")

    def role_max_turns(self, role: str) -> int:
        return int(self.data["roles"][role].get("max_turns", 20))

    # ---- mixed worker pool (mirrors dream_rsi.rollout.materialize_batch's stamping) ------------
    def worker_pool(self, spec=None, warn=None) -> list[tuple[str, int]]:
        """``[(harness, weight), ...]``, availability-checked (except the test-only ``mock``
        harness, which bypasses dream_rsi's PATH check entirely)."""
        spec = spec if spec is not None else self.data["agent"]["worker"]
        if _W.pool_names(spec) == ["mock"]:
            return [("mock", 1)]
        return _W.parse_worker_pool(spec, warn=warn)

    def worker_pool_expanded(self, spec=None, warn=None) -> list[str]:
        """Round-robin cycle list. Pool expansion only actually happens for the headless engine
        (``agent.engine == "headless"``, set in-memory by ``engines.run_headless`` for the
        duration of a headless run) -- an in-session (Claude Code) run can only ever be driven by
        the Claude session itself, so every cell's harness is "claude" there, same as dream_rsi."""
        if self.data["agent"].get("engine") != "headless":
            return ["claude"]
        return _W.expand_pool(self.worker_pool(spec=spec, warn=warn))

    def save(self) -> None:
        atomic_write_json(self.path("task.json"), self.data)

    # ---- layout ----------------------------------------------------------------
    def records_dir(self) -> str: return self.path("records")
    def nodes_file(self) -> str: return self.path("records", "nodes.jsonl")
    def contributions_file(self) -> str: return self.path("records", "contributions.jsonl")
    def assessments_file(self) -> str: return self.path("records", "assessments.jsonl")
    def compiled_file(self) -> str: return self.path("records", "compiled.jsonl")
    def harness_dir(self) -> str: return self.path("harness")
    def harness_version_dir(self, v: int) -> str: return self.path("harness", f"v{int(v):03d}")
    def cycle_dir(self, k: int) -> str: return self.path("cycles", f"cycle_{int(k):03d}")
    def credit_dir(self) -> str: return self.path("credit")
    def credit_ledger_file(self, k: int) -> str: return self.path("credit", f"ledger_cycle_{int(k):03d}.json")
    def state_file(self) -> str: return self.path("state.json")
    def loop_file(self) -> str: return self.path("loop.local.json")
    def log_file(self) -> str: return self.path("log.jsonl")

    def questions(self) -> list[str]:
        with open(self.path(self["question_file"]), "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
        return lines

    def dev_questions(self) -> list[str]:
        qf = self.get("dev_question_file")
        if not qf or not os.path.isfile(self.path(qf)):
            return []
        with open(self.path(qf), "r", encoding="utf-8") as f:
            return [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
