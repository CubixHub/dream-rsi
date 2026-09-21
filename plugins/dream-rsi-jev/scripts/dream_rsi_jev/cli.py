"""``dreamrsi-jev`` CLI: init | enable | disable | toggle | feature | doctor | status | judge."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from dream_rsi.config import Task, find_run_dir, RUN_DIRNAME
from dream_rsi.tree import atomic_write_json, read_json
from . import __version__
from .client import get_client, api_key, JevError, noul
from .config import DEFAULTS, HOOKS, jev_config, SCRIPTS_DIR

PLUGIN_ROOT = os.path.dirname(SCRIPTS_DIR)
MAIN_PLUGIN = os.path.join(os.path.dirname(PLUGIN_ROOT), "dream-rsi")
EXAMPLES = os.path.join(PLUGIN_ROOT, "examples")


def _root(args) -> str:
    root = args.root or find_run_dir()
    if not root:
        raise SystemExit(f"error: no {RUN_DIRNAME}/task.json found (run `dreamrsi init` first, or `dreamrsi-jev init --from-example jev-judge-task`)")
    return root


def _write_task(root: str, data: dict) -> None:
    atomic_write_json(os.path.join(root, "task.json"), data)


def enable(root: str) -> dict:
    data = read_json(os.path.join(root, "task.json")) or {}
    data.setdefault("jev", {})
    data["jev"]["enabled"] = True
    ext = data.setdefault("extensions", {})
    paths = list(ext.get("paths") or [])
    if SCRIPTS_DIR not in paths:
        paths.append(SCRIPTS_DIR)
    ext["paths"] = paths
    for k in ("screeners", "enrichers", "feedback", "candidate_screeners"):
        cur = list(ext.get(k) or [])
        for spec in HOOKS[k]:
            if spec not in cur:
                cur.append(spec)
        ext[k] = cur
    ext["cell_order"] = HOOKS["cell_order"]
    _write_task(root, data)
    return data


def disable(root: str) -> dict:
    data = read_json(os.path.join(root, "task.json")) or {}
    data.setdefault("jev", {})["enabled"] = False
    ext = data.get("extensions") or {}
    for k in ("screeners", "enrichers", "feedback", "candidate_screeners"):
        ext[k] = [s for s in (ext.get(k) or []) if not s.startswith("dream_rsi_jev.")]
    if (ext.get("cell_order") or "").startswith("dream_rsi_jev."):
        ext["cell_order"] = None
    data["extensions"] = ext
    _write_task(root, data)
    return data


def cmd_init(args):
    root = os.path.abspath(args.root or os.path.join(os.getcwd(), RUN_DIRNAME))
    main_bin = os.path.join(MAIN_PLUGIN, "bin", "dreamrsi")
    if args.from_example:
        ex = os.path.join(EXAMPLES, args.from_example)
        if not os.path.isdir(ex):
            raise SystemExit(f"unknown example {args.from_example} (available: {sorted(os.listdir(EXAMPLES))})")
        os.makedirs(root, exist_ok=True)
        for name in os.listdir(ex):
            s, d = os.path.join(ex, name), os.path.join(root, name)
            if os.path.isdir(s):
                shutil.copytree(s, d, dirs_exist_ok=True)
            else:
                shutil.copy2(s, d)
        # base init from the main plugin (policy, state, baseline eval) without overwriting the example's files
        import subprocess
        cmd = [main_bin, "--root", root, "init", "--force"] + (["--engine", args.engine] if args.engine else []) + \
              (["--worker", args.worker] if args.worker else [])
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            print(p.stdout + p.stderr, file=sys.stderr)
            raise SystemExit("main init failed")
        # restore the example's task.json fields on top of the defaults written by init
        ex_task = read_json(os.path.join(ex, "task.json")) or {}
        data = read_json(os.path.join(root, "task.json")) or {}
        data.update(ex_task)
        if "__JEV_JUDGE__" in (data.get("evaluate") or ""):
            data["evaluate"] = data["evaluate"].replace("__JEV_JUDGE__", os.path.join(PLUGIN_ROOT, "bin", "dreamrsi-jev-judge"))
        _write_task(root, data)
    elif not os.path.isfile(os.path.join(root, "task.json")):
        raise SystemExit("no existing run: run `dreamrsi init` first, or pass --from-example jev-judge-task")
    data = enable(root)
    if args.screening is not None:
        data.setdefault("jev", {}).setdefault("features", {}).setdefault("speculative", {})["enabled"] = args.screening
        _write_task(root, data)
    # evaluate the baseline once (judge tasks): main init already did for its own evaluator; redo with hooks active
    task = Task.load(root)
    bdir = task.baseline_dir()
    if os.path.isfile(os.path.join(bdir, task["eval_program"])):
        from dream_rsi.evaluate import evaluate_node
        v = evaluate_node(task, bdir)
        print(f"baseline evaluated: score={v['canonical']} ({v['fail_class']})")
    print(json.dumps({"ok": True, "root": root, "jev": jev_config(task)["enabled"], "client": _client_kind(task),
                      "screening": jev_config(task)["features"]["speculative"]["enabled"],
                      "next": "run the loop as usual (/dream-rsi:run, dreamrsi run, MCP) — Jev hooks are wired via task.json"}, indent=2))


def _client_kind(task) -> str:
    try:
        c = get_client(task, jev_config(task))
        return "mock" if c.is_mock else f"real ({c.model})"
    except JevError as e:
        return f"unavailable ({e})"


def cmd_toggle(args):
    root = _root(args)
    data = read_json(os.path.join(root, "task.json")) or {}
    feats = data.setdefault("jev", {}).setdefault("features", {})
    name = {"screening": "speculative"}.get(args.name, args.name)
    if name not in DEFAULTS["features"]:
        raise SystemExit(f"unknown feature {args.name}; choose from {list(DEFAULTS['features'])} (alias: screening=speculative)")
    cur = feats.get(name, {}).get("enabled", DEFAULTS["features"][name].get("enabled", True))
    new = {"on": True, "off": False, None: not cur}[args.state]
    feats.setdefault(name, {})["enabled"] = new
    _write_task(root, data)
    print(json.dumps({"feature": name, "enabled": new}))


def cmd_enable(args):
    print(json.dumps({"ok": True, "enabled": True, "root": _root(args)})) if enable(_root(args)) else None


def cmd_disable(args):
    disable(_root(args)); print(json.dumps({"ok": True, "enabled": False}))


def cmd_status(args):
    root = _root(args)
    task = Task.load(root)
    cfg = jev_config(task)
    print(json.dumps({"enabled": cfg["enabled"], "client": _client_kind(task), "model": cfg["model"],
                      "features": {k: v.get("enabled", True) for k, v in cfg["features"].items()},
                      "speculative_min_p": cfg["features"]["speculative"]["min_p"],
                      "hooks": task.data.get("extensions")}, indent=2))


def cmd_doctor(args):
    key = api_key()
    out = {"api_key": "present" if key else "missing (set TYPESAFE_API_KEY or ~/.config/dream-rsi/typesafe.env)",
           "main_plugin": os.path.isdir(MAIN_PLUGIN), "python": sys.version.split()[0]}
    if key and not args.offline:
        try:
            c = get_client(None, {"mock": False, "cache": False})
            ans = c.ask("The payout has failed for three days and the customer is furious.",
                        {"urgent": noul("Does the message convey urgency?")})
            out["live_call"] = {"ok": True, "model": c.model, "urgent_p": ans["urgent"]["noul"]}
        except JevError as e:
            out["live_call"] = {"ok": False, "error": str(e)}
    else:
        out["live_call"] = "skipped (mock mode)"
    print(json.dumps(out, indent=2))


def cmd_judge(args):
    from .judge import main as judge_main
    return judge_main([args.node_dir] + (["--rubric", args.rubric] if args.rubric else []) + (["--root", args.root] if args.root else []))


def build_parser():
    p = argparse.ArgumentParser(prog="dreamrsi-jev", description="Dream-RSI + Jev variant")
    p.add_argument("--root")
    p.add_argument("--version", action="version", version=f"dreamrsi-jev {__version__}")
    sp = p.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("init", help="enable the Jev hooks on an existing run, or scaffold an example (jev-judge-task)")
    a.add_argument("--from-example", dest="from_example"); a.add_argument("--engine"); a.add_argument("--worker")
    g = a.add_mutually_exclusive_group(); g.add_argument("--screening-on", dest="screening", action="store_true", default=None)
    g.add_argument("--screening-off", dest="screening", action="store_false")
    a.set_defaults(fn=cmd_init)
    sp.add_parser("enable").set_defaults(fn=cmd_enable)
    sp.add_parser("disable").set_defaults(fn=cmd_disable)
    tg = sp.add_parser("toggle", help="toggle a feature: screening|novelty|failure_triage|diagnosis|candidate_screen|speculative [on|off]")
    tg.add_argument("name"); tg.add_argument("state", nargs="?", choices=["on", "off"]); tg.set_defaults(fn=cmd_toggle)
    sp.add_parser("status").set_defaults(fn=cmd_status)
    d = sp.add_parser("doctor"); d.add_argument("--offline", action="store_true"); d.set_defaults(fn=cmd_doctor)
    j = sp.add_parser("judge"); j.add_argument("node_dir"); j.add_argument("--rubric"); j.set_defaults(fn=cmd_judge)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    r = args.fn(args)
    return int(r or 0)
