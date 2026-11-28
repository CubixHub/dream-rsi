"""Run directory discovery and task.json (SPEC S2/S3)."""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass

from .tree import read_json, atomic_write_json

RUN_DIRNAME = ".dream-rsi"

DEFAULTS = {
    "name": "task",
    "problem_file": "problem.md",
    "eval_program": "solution.py",
    "evaluate": "python3 evaluate.py {node_dir}",
    "eval_timeout_sec": 300,
    "eval_parallelism": None,        # concurrent evaluations (default: workers)
    "score_direction": "max",
    "score_scale": 1.0,
    "baseline_dir": "baseline",
    "workers": 4,
    "rounds_k1": 8,
    "replay_rounds_k2": 8,
    "revisions_m": 3,
    "candidates_per_revision": 1,
    "beta1": 0.01,
    "beta2": 0.005,
    "beta_sweep": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
    "pareto_lambda": 0.5,
    "selection": {"metric": "eq1", "require_pressure_to_promote": False},   # gate self-discovered (iter4 b00a00)
    "grid": {"hard_max_branch_count": 8, "hard_max_refine_count": 8,
             "fallback_branch_count": None, "fallback_refine_count": None,
             # PAPER-GAP / self-discovered (2026-09-21 self-run, iter1 b01a00 + iter2 b00a00): a cold-start grid with
             # branch_count == workers gives every policy the same forced batches, so iteration-1 dreaming can never
             # discriminate versions. One extra root creates real selection pressure at the cost of one agent call.
             "cold_start_margin": 1},
    "policy_config": {},
    "policy_limits": {"wall_sec": 30, "cpu_sec": 20, "mem_mb": 512},
    "agent": {"engine": "subagents", "model": "sonnet", "developer_model": "sonnet",
              "max_turns": 40, "worker": "claude", "worker_model": None, "developer_worker_model": None,
              "worker_timeout_sec": 3600, "worker_args": [], "command": None,
              # mixed worker pool (1.5.0, workers.py): "worker" may also be a list (["claude","agy"]) or
              # a weighted map ({"claude":2,"agy":1}) — single-string form keeps working unchanged.
              # developer_worker: single harness for dreaming; default = first pool entry.
              "developer_worker": None, "default_worker": None, "worker_models": {},
              # worker_env/worker_honcho_hooks (1.5.0, workers.run_worker): by default every worker
              # subprocess gets HONCHO_ENABLED=false in its child env, so the Honcho Claude Code
              # plugin's own ambient hooks never capture a headless worker's raw prompt as a message
              # from the user's own Honcho peer (dream-rsi's own memory layer already records
              # structured attempts/lessons; that capture would be redundant and polluting). Set
              # worker_honcho_hooks: true to opt back in, or set worker_env explicitly (merged last,
              # always wins, e.g. {"HONCHO_ENABLED": "true"}) for finer control.
              "worker_env": {}, "worker_honcho_hooks": False},
    "memory": {
        "honcho": {
            "enabled": False, "base_url": None, "workspace": None, "peer": None, "session": None,
            # continual-learning layer (memory.py/memory_record.py) — independent of the milestone
            # logger above ("enabled"); "auto" = on when the server is reachable, no network = silent no-op.
            # discovery_peer/developer_peer are "{harness}"-templated (1.5.0): one Honcho peer per
            # harness (agy-dream-discovery, claude-dream-discovery, ...), so lessons stay attributable
            # while orchestrator_peer is the harness-agnostic shared pool every harness's recall queries.
            "recall_enabled": "auto", "record_enabled": "auto", "user_peer": "user",
            "discovery_peer": "{harness}-dream-discovery", "developer_peer": "{harness}-dream-developer",
            "orchestrator_peer": "dream-rsi-pool", "top_k": 5, "timeout_sec": 5,
        },
        "llm_wiki": {
            "enabled": "auto", "base_url": None, "project": None, "write_pages": True,
            "pages_dir": "wiki/synthesis", "index_heading": None, "frontmatter_extra": {}, "top_k": 5,
            "timeout_sec": 5,
        },
        "cognee": {
            # no HTTP server: driven as a subprocess of the cognee-mcp venv's interpreter (fail-open,
            # single-writer graph — see memory_cognee.py). "auto" = on when the venv is present.
            "enabled": "auto", "venv_py": None, "env_file": None, "runner_script": None,
            "dataset": None, "recall_datasets": None,
            "write": "end_of_run",   # end_of_run (default) | per_iteration | off
            "top_k": 5, "timeout_sec": 20,
            # tokens per chunk passed explicitly to cognee.cognify: left to cognee's own auto-sizing,
            # a high-context LLM provider (e.g. MiniMax M3's 1M tokens) can turn a whole document
            # into one chunk, so CHUNKS search returns one oversized hit instead of citable passages.
            "chunk_size": 800,
        },
        "recall": {"max_chars": 3500},
    },
    "extensions": {"paths": [], "screeners": [], "enrichers": [], "feedback": [], "candidate_screeners": [], "cell_order": None},
    "directions": [],
    "history_dirs": [],
}


class ConfigError(ValueError):
    pass


def find_run_dir(start: str | None = None) -> str | None:
    """``DREAMRSI_ROOT`` > walk up from ``start``/cwd > ``$CLAUDE_PROJECT_DIR``."""
    env = os.environ.get("DREAMRSI_ROOT")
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
    root: str          # .dream-rsi directory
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
        if d["score_direction"] not in ("max", "min"):
            raise ConfigError("score_direction must be max|min")
        for k in ("workers", "rounds_k1", "replay_rounds_k2", "revisions_m", "candidates_per_revision"):
            if int(d[k]) < 1:
                raise ConfigError(f"{k} must be >= 1")
        if float(d["beta1"]) < 0 or float(d["beta2"]) < 0:
            raise ConfigError("beta1/beta2 must be >= 0")
        if not os.path.isfile(self.path(d["problem_file"])):
            raise ConfigError(f"problem_file missing: {self.path(d['problem_file'])}")
        if d["agent"]["engine"] not in ("subagents", "teammates", "headless", "mock", "workflow"):
            raise ConfigError("agent.engine must be subagents|teammates|headless|mock|workflow")
        known = ("claude", "codex", "kimi", "kimi-cli", "dsh", "agy", "custom")
        worker = d["agent"].get("worker")
        # worker may be a single name, a comma-separated string (optionally "name:weight" per
        # token), a list, or a {name: weight} map (mixed worker pool, 1.5.0, workers.py) — validate
        # every named entry, not just the whole value.
        from .workers import pool_names
        for name in (pool_names(worker) if worker is not None else []):
            if name not in known:
                raise ConfigError(f"agent.worker entry {name!r} must be one of claude|codex|kimi|kimi-cli|dsh|agy|custom")
        dw = d["agent"].get("developer_worker")
        if dw is not None and dw not in known:
            raise ConfigError("agent.developer_worker must be one of claude|codex|kimi|kimi-cli|dsh|agy|custom")

    # ---- accessors -------------------------------------------------------------
    def __getitem__(self, k):
        return self.data[k]

    def path(self, *parts) -> str:
        return os.path.join(self.root, *parts)

    @property
    def project_dir(self) -> str:
        return os.path.dirname(self.root)

    @property
    def workers(self) -> int: return int(self.data["workers"])
    @property
    def k1(self) -> int: return int(self.data["rounds_k1"])
    @property
    def k2(self) -> int: return int(self.data["replay_rounds_k2"])
    @property
    def m(self) -> int: return int(self.data["revisions_m"])

    @property
    def fallback_branch_count(self) -> int:
        v = self.data["grid"].get("fallback_branch_count")
        if v:
            return int(v)
        margin = int(self.data["grid"].get("cold_start_margin", 1) or 0)
        return min(self.workers + margin, int(self.data["grid"]["hard_max_branch_count"]))

    @property
    def fallback_refine_count(self) -> int:
        v = self.data["grid"].get("fallback_refine_count")
        return int(v) if v is not None else min(max(0, self.k1 - 1), int(self.data["grid"]["hard_max_refine_count"]))

    def canonical(self, raw) -> float | None:
        if raw is None:
            return None
        s = float(raw) * float(self.data["score_scale"])
        return -s if self.data["score_direction"] == "min" else s

    def save(self) -> None:
        atomic_write_json(self.path("task.json"), self.data)

    # ---- layout ----------------------------------------------------------------
    def runs_dir(self) -> str: return self.path("runs")
    def dreams_dir(self) -> str: return self.path("dreams")
    def policies_dir(self) -> str: return self.path("policies")
    def policy_file(self) -> str: return self.path("policies", "policy.py")
    def iteration_dir(self, t: int) -> str: return self.path("runs", f"iter_{int(t):04d}")
    def dream_dir(self, t: int) -> str: return self.path("dreams", f"iter_{int(t):04d}")
    def state_file(self) -> str: return self.path("state.json")
    def loop_file(self) -> str: return self.path("loop.local.json")
    def log_file(self) -> str: return self.path("log.jsonl")
    def baseline_dir(self) -> str: return self.path(self.data["baseline_dir"])
