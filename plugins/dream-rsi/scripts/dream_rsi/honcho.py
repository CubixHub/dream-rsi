"""Optional Honcho logging (HARNESSES.md "Honcho"). Fail-open: never raises into the loop."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from .tree import read_json

DEFAULT_URL = "http://127.0.0.1:8000"


def _api_key() -> str | None:
    k = os.environ.get("HONCHO_API_KEY")
    if k:
        return k
    env = os.path.expanduser("~/.config/memory-stack/honcho.env")
    if os.path.isfile(env):
        with open(env, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("HONCHO_API_KEY="):
                    return line.split("=", 1)[1].strip().strip("'\"")
    cfg = read_json(os.path.expanduser("~/.honcho/config.json")) or {}
    return cfg.get("apiKey")


class HonchoLogger:
    def __init__(self, task_name: str, cfg: dict | None, project_dir: str):
        cfg = dict(cfg or {})
        self.enabled = bool(cfg.get("enabled")) or os.environ.get("DREAMRSI_HONCHO") == "1"
        self.base = (cfg.get("base_url") or os.environ.get("HONCHO_API_URL") or DEFAULT_URL).rstrip("/")
        self.workspace = cfg.get("workspace") or os.environ.get("HONCHO_WORKSPACE_ID") or "infra"
        self.peer = cfg.get("peer") or os.environ.get("DREAMRSI_PEER") or "claude"
        self.session = cfg.get("session") or f"dream-rsi-{task_name}"
        self.project_dir = project_dir
        self._ready = False
        self.last_error = None

    def _post(self, path: str, body: dict) -> dict | None:
        key = _api_key()
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {key}"} if key else {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            if e.code in (409, 422):      # already exists
                return {}
            self.last_error = f"HTTP {e.code} {path}"
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"
        return None

    def _ensure(self) -> bool:
        if self._ready:
            return True
        ws = self.workspace
        self._post("/v3/workspaces", {"id": ws})
        self._post(f"/v3/workspaces/{ws}/peers", {"id": self.peer})
        r = self._post(f"/v3/workspaces/{ws}/sessions",
                       {"id": self.session, "metadata": {"kind": "dream-rsi", "project_dir": self.project_dir},
                        "peers": {self.peer: {"observe_me": False, "observe_others": True}}})
        self._ready = r is not None
        return self._ready

    def event(self, event: str, **fields) -> bool:
        if not self.enabled:
            return False
        if not self._ensure():
            return False
        text = f"[dream-rsi:{event}] " + json.dumps(fields, default=str, sort_keys=True)[:4000]
        r = self._post(f"/v3/workspaces/{self.workspace}/sessions/{self.session}/messages",
                       {"messages": [{"peer_id": self.peer, "content": text,
                                      "metadata": {"event": event, "source": "dream-rsi"}}]})
        return r is not None


MILESTONES = {"iteration_frozen", "policy_selected", "run_done", "policy_failed_online", "dream_started"}
