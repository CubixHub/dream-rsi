#!/usr/bin/env python3
"""cognee_runner.py — standalone subprocess helper that talks to Cognee's V1 API
(add/cognify/search). Not part of the ``dream_rsi`` package and imports nothing from it: it is always
invoked as ``<cognee-venv>/bin/python cognee_runner.py <subcommand> ...`` by ``memory_cognee.py``, so
it runs already inside the venv that has ``cognee`` installed (no ``os.execv`` re-exec needed, unlike
the standalone ``cognee-ingest.py`` reference this pattern is drawn from).

Subcommands (each prints exactly one JSON object to stdout and exits 0 on success, non-zero on
failure; stderr carries human-readable progress for the detached log file):

  search      --query TEXT --datasets d1,d2 [--top-k N]
              -> {"ok": true, "results": [{"text": "...", "dataset": "..."}]}
              Vector-only chunk search (``SearchType.CHUNKS``): no LLM call, fast. Each hit's text
              is capped (``MAX_HIT_CHARS``) so one oversized legacy chunk can never blow the prompt
              budget — see the chunk_size note below.

  add-cognify --dataset DS --lock-file PATH [--llm auto|primary|local] [--chunk-size N] FILE [FILE ...]
              Adds the given files to dataset DS and builds the graph (``cognee.add`` +
              ``cognee.cognify``). Always removes ``--lock-file`` when done (success or failure) —
              the caller writes it before spawning this process. ``--chunk-size`` (tokens, default
              800) is passed through explicitly: left to cognee's own auto-sizing (min of the
              embedding model's token limit and half the LLM's context), a provider with a huge
              context (e.g. MiniMax M3's 1M tokens) can turn an entire document into ONE chunk, so a
              CHUNKS search later returns one gigantic hit instead of citable passages.
              -> {"ok": true} or {"ok": false, "error": "..."}

Both subcommands refuse the retired ``dev`` dataset and any dataset starting with ``restricted`` (another
project's data) for writes; ``search`` is read-only and not restricted by name.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
DEFAULT_ENV_FILE = HOME / ".config/memory-stack/cognee.env"
LOCKED_MARKERS = ("Resource temporarily unavailable", "Could not set lock on file", "database is locked")
DEFAULT_CHUNK_SIZE = 800     # tokens; fits nomic-embed-text, keeps passages citable
MAX_HIT_CHARS = 1500         # per-hit cap so one oversized (legacy) chunk can't blow the prompt budget


def _refuse(dataset: str) -> str | None:
    if dataset == "dev":
        return "dataset 'dev' is retired"
    if dataset.startswith("restricted"):
        return "dataset belongs to another project (restricted)"
    return None


def load_env(path: Path) -> dict:
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _primary_reachable(env: dict) -> bool:
    endpoint = env.get("COGNEE_PRIMARY_LLM_ENDPOINT", "")
    if not endpoint:
        return False
    req = urllib.request.Request(endpoint.rstrip("/") + "/models",
                                 headers={"Authorization": f"Bearer {env.get('COGNEE_PRIMARY_LLM_API_KEY', 'none')}"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001
        return False


def _select_llm(env: dict, choice: str) -> str:
    tier = "PRIMARY" if choice == "primary" or (choice == "auto" and _primary_reachable(env)) else "FALLBACK"
    for key in ("PROVIDER", "MODEL", "ENDPOINT", "API_KEY"):
        if env.get(f"COGNEE_{tier}_LLM_{key}") is not None:
            os.environ[f"LLM_{key}"] = env[f"COGNEE_{tier}_LLM_{key}"]
    if tier == "PRIMARY" and env.get("COGNEE_PRIMARY_LLM_ARGS"):
        os.environ["LLM_ARGS"] = env["COGNEE_PRIMARY_LLM_ARGS"]
    else:
        os.environ.pop("LLM_ARGS", None)
    return f"{tier.lower()} {os.environ.get('LLM_MODEL', '?')}"


def _load_generic_env(env_file: Path) -> dict:
    env = load_env(env_file)
    for k, v in env.items():
        if not k.startswith(("COGNEE_PRIMARY_", "COGNEE_FALLBACK_")):
            os.environ.setdefault(k, v)
    return env


def _is_locked_error(exc: Exception) -> bool:
    s = str(exc)
    return any(m in s for m in LOCKED_MARKERS)


async def _search(query: str, datasets: list[str], top_k: int) -> dict:
    import cognee
    from cognee.modules.search.types import SearchType
    results = await cognee.search(query, query_type=SearchType.CHUNKS, datasets=datasets or None, top_k=top_k)
    out = []
    for r in results or []:
        sr = getattr(r, "search_result", r)
        dataset_name = getattr(r, "dataset_name", None)
        items = sr if isinstance(sr, list) else [sr]
        for item in items:
            if isinstance(item, dict):
                text = item.get("text") or json.dumps(item)[:MAX_HIT_CHARS]
            else:
                text = str(item)
            out.append({"text": str(text)[:MAX_HIT_CHARS], "dataset": dataset_name})
    return {"ok": True, "results": out}


async def _add_cognify(files: list[str], dataset: str, llm_choice: str, env: dict, chunk_size: int) -> dict:
    import cognee
    print(f"add -> {dataset}: {len(files)} file(s)", file=sys.stderr, flush=True)
    await cognee.add(files, dataset_name=dataset)
    tier = _select_llm(env, llm_choice)
    host = urlparse(os.environ.get("LLM_ENDPOINT", "")).hostname or "localhost"
    print(f"cognify {dataset}: llm={tier} @ {host}, chunk_size={chunk_size} tokens", file=sys.stderr, flush=True)
    await cognee.cognify(datasets=[dataset], chunk_size=chunk_size)
    print("done", file=sys.stderr, flush=True)
    return {"ok": True}


def cmd_search(args) -> int:
    _load_generic_env(Path(args.env_file))
    datasets = [d.strip() for d in (args.datasets or "").split(",") if d.strip()]
    try:
        result = asyncio.run(_search(args.query, datasets, args.top_k))
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(e).__name__}: {e}", "locked": _is_locked_error(e)}
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


def cmd_add_cognify(args) -> int:
    reason = _refuse(args.dataset)
    if reason:
        print(json.dumps({"ok": False, "error": reason}))
        return 2
    env = _load_generic_env(Path(args.env_file))
    try:
        result = asyncio.run(_add_cognify(args.files, args.dataset, args.llm, env, args.chunk_size))
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(e).__name__}: {e}", "locked": _is_locked_error(e)}
    finally:
        try:
            os.unlink(args.lock_file)
        except OSError:
            pass
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search")
    s.add_argument("--query", required=True)
    s.add_argument("--datasets", default="")
    s.add_argument("--top-k", type=int, default=5)
    s.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    s.set_defaults(fn=cmd_search)

    a = sub.add_parser("add-cognify")
    a.add_argument("files", nargs="+")
    a.add_argument("--dataset", required=True)
    a.add_argument("--lock-file", required=True)
    a.add_argument("--llm", choices=["local", "auto", "primary"], default="auto")
    a.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    a.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    a.set_defaults(fn=cmd_add_cognify)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
