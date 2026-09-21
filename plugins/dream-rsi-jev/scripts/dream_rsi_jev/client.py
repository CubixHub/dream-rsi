"""TypeSafe System One client (stdlib HTTP), a deterministic mock, and an on-disk answer cache.

API (docs.typesafe.ai/api): POST https://api.typesafe.ai/v1/systemone
  {"state": ..., "model": "jev-latest", "questions": {id: {"type": noul|choice|score, "instructions", "criteria"}}}
  -> {"model": ..., "answers": {id: {"type":"noul","noul":p} | {"type":"choice","choice","probabilities","confidence"}
                                  | {"type":"score","score","probabilities","confidence","legend"}}, "usage": {...}}
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_URL = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-latest"


def api_key() -> str | None:
    k = os.environ.get("TYPESAFE_API_KEY")
    if k:
        return k
    for p in (os.path.expanduser("~/.config/dream-rsi/typesafe.env"), os.path.expanduser("~/.config/typesafe/typesafe.env")):
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("TYPESAFE_API_KEY="):
                        return line.split("=", 1)[1].strip().strip("'\"")
    return None


class JevError(RuntimeError):
    pass


def _norm_state(state):
    return state if isinstance(state, (str, dict, list)) else json.dumps(state, default=str)


class JevClient:
    """Real client. ``ask`` returns the ``answers`` map. Retries 429/529 with backoff."""

    def __init__(self, key: str, model: str = DEFAULT_MODEL, url: str = DEFAULT_URL, timeout: float = 30.0,
                 cache_dir: str | None = None, retries: int = 4, log_path: str | None = None):
        self.key, self.model, self.url, self.timeout, self.cache_dir, self.retries = key, model, url, timeout, cache_dir, retries
        self.log_path = log_path
        self.is_mock = False
        self.calls = 0
        self.cache_hits = 0

    def _ledger(self, feature: str, n_questions: int, cache_hit: bool, latency_ms: float, usage: dict | None, error: str | None = None):
        """Self-discovered (iter2 b02a00): the evaluator's own cost was invisible. One event per call in log.jsonl."""
        if not self.log_path:
            return
        try:
            from dream_rsi.state import log_event
            log_event(self.log_path, "jev_call", feature=feature, model=self.model, questions=n_questions,
                      cache_hit=cache_hit, latency_ms=round(latency_ms, 1),
                      input_tokens=(usage or {}).get("input_tokens"), output_tokens=(usage or {}).get("output_tokens"),
                      error=error)
        except Exception:  # noqa: BLE001
            pass

    def ask(self, state, questions: dict, feature: str = "unlabeled") -> dict:
        body = {"state": _norm_state(state), "model": self.model, "questions": questions}
        raw = json.dumps(body, sort_keys=True, default=str)
        h = hashlib.sha256(raw.encode()).hexdigest()[:24]
        cpath = os.path.join(self.cache_dir, f"{h}.json") if self.cache_dir else None
        t0 = time.time()
        if cpath and os.path.isfile(cpath):
            with open(cpath, "r", encoding="utf-8") as f:
                self.cache_hits += 1
                rec = json.load(f)
            self._ledger(feature, len(questions), True, (time.time() - t0) * 1000, rec.get("usage"))
            return rec["answers"]
        delay = 1.0
        last = None
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(self.url, data=raw.encode(), method="POST",
                                         headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    resp = json.loads(r.read().decode())
                self.calls += 1
                if cpath:
                    os.makedirs(self.cache_dir, exist_ok=True)
                    with open(cpath, "w", encoding="utf-8") as f:
                        json.dump({"request": body, "answers": resp.get("answers", {}), "model": resp.get("model"),
                                   "usage": resp.get("usage"), "t": time.time()}, f)
                self._ledger(feature, len(questions), False, (time.time() - t0) * 1000, resp.get("usage"))
                return resp.get("answers", {})
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}"
                if e.code in (429, 529) and attempt < self.retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                self._ledger(feature, len(questions), False, (time.time() - t0) * 1000, None, last)
                raise JevError(last)
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {e}"
                if attempt < self.retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise JevError(last)
        raise JevError(last or "unknown error")


class MockJevClient:
    """Deterministic stand-in: answers derive from a hash of (question id, instructions, state).

    Good enough to exercise every code path and to make tests reproducible; it knows nothing.
    """

    def __init__(self, model: str = "jev-mock"):
        self.model = model
        self.is_mock = True
        self.calls = 0
        self.cache_hits = 0

    @staticmethod
    def _u(seed: str) -> float:
        h = int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16)
        return (h % 10000) / 10000.0

    def ask(self, state, questions: dict, feature: str = "unlabeled") -> dict:
        self.calls += 1
        s = json.dumps(_norm_state(state), sort_keys=True, default=str)
        out = {}
        for qid, q in questions.items():
            seed = f"{qid}|{json.dumps(q.get('instructions'), sort_keys=True, default=str)}|{s}"
            u = self._u(seed)
            t = q["type"]
            if t == "noul":
                out[qid] = {"type": "noul", "noul": round(u, 4)}
            elif t == "choice":
                opts = list(q["criteria"].keys()) if isinstance(q["criteria"], dict) else list(q["criteria"])
                k = int(u * len(opts)) % len(opts)
                probs = {o: 0.0 for o in opts}
                probs[opts[k]] = round(0.5 + 0.5 * self._u(seed + "c"), 4)
                rest = 1.0 - probs[opts[k]]
                others = [o for o in opts if o != opts[k]]
                for o in others:
                    probs[o] = round(rest / max(1, len(others)), 4)
                out[qid] = {"type": "choice", "choice": opts[k], "probabilities": probs, "confidence": probs[opts[k]]}
            elif t == "score":
                levels = list(q["criteria"])
                n = len(levels)
                center = u * (n - 1)
                probs = {}
                tot = 0.0
                for i in range(n):
                    w = max(0.0, 1.0 - abs(i - center))
                    probs[str(i)] = w
                    tot += w
                probs = {k: round(v / tot, 4) for k, v in probs.items()}
                out[qid] = {"type": "score", "score": round(center, 4), "probabilities": probs,
                            "confidence": round(max(probs.values()), 4), "legend": {str(i): levels[i] for i in range(n)}}
            else:
                raise JevError(f"unknown question type {t}")
        return out


def get_client(task=None, cfg: dict | None = None):
    """Pick real vs mock from config/env: ``jev.mock`` true/false, else mock when no key."""
    cfg = cfg or {}
    mock = cfg.get("mock")
    if os.environ.get("DREAMRSI_JEV_MOCK") in ("1", "true"):
        mock = True
    key = api_key()
    if mock is None:
        mock = key is None
    if mock:
        return MockJevClient()
    if not key:
        raise JevError("no TypeSafe API key: set TYPESAFE_API_KEY or ~/.config/dream-rsi/typesafe.env, or jev.mock=true")
    cache_dir = None
    if task is not None and cfg.get("cache", True):
        cache_dir = task.path("jev-cache")
    return JevClient(key, model=cfg.get("model", DEFAULT_MODEL), url=cfg.get("url", DEFAULT_URL),
                     timeout=float(cfg.get("timeout_sec", 30)), cache_dir=cache_dir,
                     log_path=(task.log_file() if task is not None else None))


# ---- helpers shared by features ------------------------------------------------------------------
def noul(instructions, **extra) -> dict:
    return {"type": "noul", "instructions": instructions, **extra}


def choice(instructions, criteria: dict) -> dict:
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def score(instructions, levels: list) -> dict:
    if not (2 <= len(levels) <= 10):
        raise JevError("score needs 2..10 levels")
    return {"type": "score", "instructions": instructions, "criteria": list(levels)}


def expected_unit(ans: dict) -> float | None:
    """Score answer -> position in [0,1]."""
    if not ans or ans.get("type") != "score":
        return None
    n = len(ans.get("legend") or ans.get("probabilities") or {})
    if n <= 1:
        return None
    return float(ans["score"]) / (n - 1)


def clip_text(s: str | None, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n] + f"\n…[truncated {len(s) - n} chars]"
