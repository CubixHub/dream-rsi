"""Variant configuration: the ``jev`` section of task.json plus the ``extensions`` wiring."""
from __future__ import annotations

import copy
import os

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "enabled": True,
    "model": "jev-latest",
    "mock": None,                    # None = auto (mock when no API key); true/false to force
    "cache": True,
    "timeout_sec": 30,
    "screening_budget": {"max_skip_fraction": 0.5, "min_evaluated": 1},   # per round: never skip more than this
    "features": {
        # 1. failure triage (enricher)
        "failure_triage": {"enabled": True, "override_fail_class": True, "min_confidence": 0.6},
        # 2. novelty + mechanism tagging (screener + enricher)
        # self-discovered (iter4 b01a00/b01a01): tiered priors — the newest full_detail_n in full, the rest as digests
        "novelty": {"enabled": True, "max_prior": 12, "excerpt_chars": 1200, "duplicate_threshold": 0.10,
                    "skip_duplicates": True, "full_detail_n": 4, "digest_chars": 200, "min_mechanism_confidence": 0.5,
                    "taxonomy": {"data-structure": "changes the core data structure or representation",
                                 "algorithm": "changes the algorithmic approach or complexity class",
                                 "parameter-tuning": "keeps the mechanism, adjusts constants/thresholds/sizes",
                                 "parallelism": "changes how work is split, batched, vectorized or parallelized",
                                 "numerics": "changes precision, stability, approximation or numeric method",
                                 "bugfix": "targets a specific defect found in an earlier attempt",
                                 "hybrid": "combines two or more previously tried mechanisms",
                                 "other": "none of the above"}},
        # 3. Jev rubric evaluator (used via task.json evaluate = dreamrsi-jev-judge …)
        # self-discovered (iter1 b02a00): weight each dimension by its answer confidence; floor keeps a coin-flip dimension in play
        "judge": {"rubric": "rubric.json", "confidence_floor": 0.35},
        # 4. replay-trajectory diagnosis for the developer (feedback)
        # self-discovered (iter1 b02a01): the five diagnoses need a multi-round trajectory; skip the call otherwise
        "diagnosis": {"enabled": True, "min_rounds": 2},
        # 5. candidate policy pre-screen
        "candidate_screen": {"enabled": True, "mode": "warn", "reject_threshold": 0.85},
        # 6. speculative pre-evaluation screening (defaulted ON, toggle with `dreamrsi-jev toggle screening off`)
        "speculative": {"enabled": True, "min_p": 0.15, "order_cells": True, "artifact_chars": 4000},
    },
}

HOOKS = {
    "paths": [SCRIPTS_DIR],
    "screeners": ["dream_rsi_jev.screen:screen"],
    "enrichers": ["dream_rsi_jev.enrich:enrich"],
    "feedback": ["dream_rsi_jev.feedback:feedback"],
    "candidate_screeners": ["dream_rsi_jev.candidate_screen:screen_candidate"],
    "cell_order": "dream_rsi_jev.screen:cell_order",
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def jev_config(task) -> dict:
    return _merge(DEFAULTS, task.data.get("jev") or {})


def feature(task, name: str) -> dict:
    return jev_config(task)["features"].get(name, {})


def enabled(task, name: str) -> bool:
    c = jev_config(task)
    return bool(c.get("enabled", True)) and bool(feature(task, name).get("enabled", True))
