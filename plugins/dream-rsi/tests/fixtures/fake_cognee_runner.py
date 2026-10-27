#!/usr/bin/env python3
"""Fake stand-in for ``cognee_runner.py`` used by ``test_memory_cognee.py``: same CLI contract
(``search`` / ``add-cognify``), but emulates success, timeout, a locked-graph error, and malformed
output based on markers in the query/dataset — never imports or touches real Cognee data.

Run with the system python3 (``sys.executable`` in tests), never the real cognee venv.
"""
import argparse
import json
import os
import sys
import time
import uuid


def cmd_search(args) -> int:
    q = args.query
    if "TIMEOUT_TEST" in q:
        time.sleep(5)
        return 0
    if "LOCKED_TEST" in q:
        print(json.dumps({"ok": False, "locked": True,
                          "error": "IO exception: Could not set lock on file ... (Resource temporarily unavailable)"}))
        return 1
    if "MALFORMED_TEST" in q:
        print("this is not json at all {{{")
        return 0
    if "ERROR_TEST" in q:
        print(json.dumps({"ok": False, "error": "boom"}))
        return 1
    if "OVERSIZED_TEST" in q:
        # simulate a legacy chunk ingested before chunk_size was passed explicitly (whole-document chunk)
        huge = "x" * 5000
        print(json.dumps({"ok": True, "results": [{"text": huge, "dataset": "tenstorrent"}]}))
        return 0
    if "REAL_SHAPE_TEST" in q:
        # the real cognee_runner.py's serialize_hit() output shape after the live-run UUID-
        # serialization fix (independent review, 2026-10-26): id is a UUID rendered as a plain
        # string (JSON has no UUID type) plus a numeric score — exercises memory_cognee.
        # search_chunks()'s parsing of these extra fields end to end, not just the simplified
        # {"text","dataset"}-only shape the other fake-runner cases emit.
        hits = [{"text": f"real-shaped hit about: {q}", "dataset": d, "id": str(uuid.uuid4()), "score": 0.87}
               for d in (args.datasets or "").split(",") if d]
        print(json.dumps({"ok": True, "results": hits}))
        return 0
    results = [{"text": f"fake chunk about: {q}", "dataset": d} for d in (args.datasets or "").split(",") if d]
    print(json.dumps({"ok": True, "results": results}))
    return 0


def cmd_add_cognify(args) -> int:
    try:
        receipt = {"dataset": args.dataset, "files": args.files, "lock_file": args.lock_file,
                   "chunk_size": args.chunk_size}
        receipt_path = os.environ.get("FAKE_COGNEE_RECEIPT")
        if receipt_path:
            with open(receipt_path, "w", encoding="utf-8") as f:
                json.dump(receipt, f)
        if args.dataset == "FAIL_TEST":
            print(json.dumps({"ok": False, "error": "simulated failure"}))
            return 1
        if args.dataset == "SLOW_TEST":
            time.sleep(float(os.environ.get("FAKE_COGNEE_SLEEP", "1.0")))
        print(json.dumps({"ok": True}))
        return 0
    finally:
        try:
            os.unlink(args.lock_file)
        except OSError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("--query", required=True)
    s.add_argument("--datasets", default="")
    s.add_argument("--top-k", type=int, default=5)
    s.add_argument("--env-file", default="")
    s.set_defaults(fn=cmd_search)
    a = sub.add_parser("add-cognify")
    a.add_argument("files", nargs="+")
    a.add_argument("--dataset", required=True)
    a.add_argument("--lock-file", required=True)
    a.add_argument("--llm", default="auto")
    a.add_argument("--chunk-size", type=int, default=800)
    a.add_argument("--env-file", default="")
    a.set_defaults(fn=cmd_add_cognify)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
