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


# ---- run lock (single-machine mutual exclusion for state advancement) --------------------------
class LockHeld(RuntimeError):
    def __init__(self, owner: dict):
        super().__init__(f"lock held by {owner}")
        self.owner = owner


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


class RunLock:
    """``O_EXCL`` lock file with pid liveness and a TTL fallback (cross-machine). Non-blocking."""

    def __init__(self, path: str, owner: str = "step", ttl_sec: float = 3600.0):
        self.path = path
        self.owner = owner
        self.ttl = float(ttl_sec)
        self.held = False

    def _read(self) -> dict | None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None

    def _stale(self, rec: dict | None) -> bool:
        if not rec:
            return True
        same_host = rec.get("host") == os.uname().nodename
        if same_host and not _pid_alive(rec.get("pid", -1)):
            return True
        return (time.time() - float(rec.get("t", 0))) > self.ttl

    def acquire(self) -> None:
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                rec = self._read()
                if self._stale(rec):
                    try:
                        os.unlink(self.path)
                    except OSError:
                        pass
                    continue
                raise LockHeld(rec or {})
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"owner": self.owner, "pid": os.getpid(), "host": os.uname().nodename,
                           "t": time.time(), "ts": now_iso()}, f)
            self.held = True
            return
        raise LockHeld(self._read() or {})

    def release(self) -> None:
        if self.held:
            try:
                os.unlink(self.path)
            except OSError:
                pass
            self.held = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
