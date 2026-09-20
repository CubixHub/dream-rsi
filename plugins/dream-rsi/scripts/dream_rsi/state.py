"""Run state machine (SPEC S9) and event log."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone

from .tree import atomic_write_json, read_json

PHASES = ("idle", "explore", "dream", "done")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_state() -> dict:
    return {"schema": 1, "iteration": 1, "phase": "idle", "substep": "", "target_iterations": 1,
            "completed_iterations": 0, "current_version": None, "started_at": now_iso(),
            "updated_at": now_iso(), "last_error": None, "cost": {"agent_calls": 0, "developer_calls": 0,
                                                                  "replay_cells": 0, "replay_reveals": 0}}


class State:
    def __init__(self, path: str):
        self.path = path
        self.data = read_json(path) or default_state()

    def save(self) -> None:
        self.data["updated_at"] = now_iso()
        atomic_write_json(self.path, self.data)

    def __getitem__(self, k): return self.data[k]
    def __setitem__(self, k, v): self.data[k] = v
    def get(self, k, d=None): return self.data.get(k, d)

    def set(self, **kw) -> None:
        self.data.update(kw)
        self.save()

    def bump(self, key: str, n: int = 1) -> None:
        self.data.setdefault("cost", {})
        self.data["cost"][key] = int(self.data["cost"].get(key, 0)) + n


def log_event(path: str, event: str, **fields) -> None:
    rec = {"ts": now_iso(), "t": time.time(), "event": event, **fields}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")
