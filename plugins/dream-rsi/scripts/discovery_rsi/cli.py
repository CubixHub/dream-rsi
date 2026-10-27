"""``discoveryrsi`` CLI: the DiscoveryRSI loop runtime, native to the dream-rsi plugin."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from dream_rsi.tree import atomic_write_json, read_json
from dream_rsi.state import State, now_iso

from . import __version__
from .config import Task, ConfigError, find_run_dir, RUN_DIRNAME, DEFAULTS
from .records import RecordStore
from . import state as S
from . import harness as H
from . import credit as C
from . import export_sft as SFT
from . import export_wiki as WIKI

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEMPLATES = os.path.join(PLUGIN_ROOT, "templates", "discovery-rsi")


class CliError(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


def _task(args) -> Task:
    root = args.root or find_run_dir()
    if not root:
        raise CliError(f"no {RUN_DIRNAME}/task.json found (run `discoveryrsi init` or pass --root)")
    return Task.load(root)


def render_prompt(action: dict) -> str:
    a = action.get("action")
    if a == "spawn_roles":
        cells = action.get("cells", [])
        lines = [f"DiscoveryRSI cycle {action.get('cycle')} round {action.get('round')} "
                 f"({action.get('substep')}). {action.get('message')}"]
        for c in cells:
            lines.append(f"  - {c['id']} [{c['role']}, model={c['model']}]: prompt = contents of {c['prompt_file']}")
        if not cells:
            lines = [f"DiscoveryRSI: all cells of this substep already have output; run `discoveryrsi step` "
                     f"(non-dry) to process them."]
        lines.append("When every agent has returned, run `discoveryrsi step` and follow its next action.")
        return "\n".join(lines)
    if a == "busy":
        return "DiscoveryRSI: another `discoveryrsi step` is advancing the run. Wait 5s and retry."
    if a == "done":
        return "DiscoveryRSI run complete. Run `discoveryrsi report` and summarize the result."
    return f"DiscoveryRSI: {a} — {action.get('message', '')}. Run `discoveryrsi step` to continue."


# ------------------------------------------------------------------ commands
def cmd_init(args):
    root = os.path.abspath(args.root or os.path.join(os.getcwd(), RUN_DIRNAME))
    if os.path.isfile(os.path.join(root, "task.json")) and not args.force:
        raise CliError(f"{root} already initialized (use --force to overwrite task.json)")
    os.makedirs(root, exist_ok=True)
    data = json.loads(json.dumps(DEFAULTS))
    if args.from_example:
        ex = os.path.join(TEMPLATES, "examples", args.from_example)
        if not os.path.isdir(ex):
            avail = sorted(os.listdir(os.path.join(TEMPLATES, "examples"))) if os.path.isdir(os.path.join(TEMPLATES, "examples")) else []
            raise CliError(f"unknown example {args.from_example} (available: {avail})")
        for name in os.listdir(ex):
            s, d = os.path.join(ex, name), os.path.join(root, name)
            if name == "task.json":
                from .config import _merge
                data = _merge(data, read_json(s))
                continue
            if os.path.isdir(s):
                shutil.copytree(s, d, dirs_exist_ok=True)
            else:
                shutil.copy2(s, d)
    elif not os.path.isfile(os.path.join(root, "question.md")):
        shutil.copy2(os.path.join(TEMPLATES, "question_template.md"), os.path.join(root, "question.md"))
    for k in ("rounds", "fanout", "max_cycles"):
        v = getattr(args, k, None)
        if v is not None:
            data[k] = v
    if getattr(args, "name", None) is not None:
        data["name"] = args.name
    if getattr(args, "worker", None) is not None:
        data.setdefault("agent", {})["worker"] = args.worker
    atomic_write_json(os.path.join(root, "task.json"), data)
    gi = os.path.join(root, ".gitignore")
    if not os.path.isfile(gi):
        with open(gi, "w") as f:
            f.write("loop.local.json\n__pycache__/\n")
    task0 = Task.load(root)
    S._state_load(task0)
    print(json.dumps({"ok": True, "root": root, "task": data["name"],
                      "next": "edit question.md, then `discoveryrsi step` or /dream-rsi:discover-run"}, indent=2))


def cmd_step(args):
    task = _task(args)
    st = S._state_load(task)
    if args.target is not None:
        st.set(target_cycles=int(args.target))
    try:
        action = S.compute_step(task, dry=args.dry, force=args.force)
    except Exception as e:  # noqa: BLE001
        st.set(last_error=f"{type(e).__name__}: {e}")
        raise
    if args.format == "prompt":
        print(render_prompt(action))
    else:
        print(json.dumps(action, indent=2, default=str))


def cmd_status(args):
    task = _task(args)
    st = S._state_load(task)
    if args.brief:
        print(S.brief(task, st))
    else:
        print(json.dumps({"state": st.data, "brief": S.brief(task, st)}, indent=2))


def cmd_report(args):
    task = _task(args)
    st = S._state_load(task)
    store = RecordStore(task)
    print(S._brief(task, st, store))


def cmd_credit(args):
    task = _task(args)
    store = RecordStore(task)
    ledger = C.compute_ledger(store, task["credit"])
    print(json.dumps(ledger.to_dict(), indent=2, default=str))


def cmd_replay(args):
    """Inspect harness lineage/diagnosis/verdicts (debug; does not advance state)."""
    task = _task(args)
    print(json.dumps({
        "current_version": H.current_version(task),
        "lineage": read_json(task.path("harness", "lineage.json")) or {},
    }, indent=2, default=str))


def cmd_cancel(args):
    task = _task(args)
    if os.path.isfile(task.loop_file()):
        os.unlink(task.loop_file())
    print("DiscoveryRSI loop marker removed; run state kept on disk. Use `discoveryrsi step` to continue manually.")


def cmd_loop(args):
    task = _task(args)
    if args.loop_cmd == "start":
        st = S._state_load(task)
        st.set(target_cycles=int(args.cycles))
        if st["phase"] == "done":
            st.set(phase="research", substep="lead", cycle=int(st["completed_cycles"]))
        atomic_write_json(task.loop_file(), {"session_id": args.session_id or "", "target_cycles": int(args.cycles),
                                             "started_at": now_iso()})
        print(json.dumps({"ok": True, "loop": task.loop_file(), "target_cycles": int(args.cycles)}))
    elif args.loop_cmd == "stop":
        if os.path.isfile(task.loop_file()):
            os.unlink(task.loop_file())
        print(json.dumps({"ok": True, "stopped": True}))
    elif args.loop_cmd == "status":
        print(json.dumps(read_json(task.loop_file()) or {"active": False}))


def cmd_run(args):
    task = _task(args)
    st = S._state_load(task)
    st.set(target_cycles=int(args.cycles))
    if st["phase"] == "done":
        st.set(phase="research", substep="lead", cycle=int(st["completed_cycles"]))
    from .engines import run_headless
    action = run_headless(task, worker=args.worker, model=args.model, max_steps=args.max_steps, quiet=args.quiet)
    print(action.get("report", json.dumps(action, indent=2, default=str)))


def cmd_export_sft(args):
    task = _task(args)
    n = SFT.export(task, args.out, cycle=args.cycle)
    print(json.dumps({"ok": True, "out": args.out, "records_written": n}))


def cmd_export_wiki(args):
    task = _task(args)
    n = WIKI.export(task, args.wiki, select_top_n=args.top_n, force=args.force, page_type=args.page_type)
    print(json.dumps({"ok": True, "wiki": args.wiki, "pages_written": n, "page_type": args.page_type}))


def cmd_mcp(args):
    from . import mcp_tools
    mcp_tools.serve_standalone()


def cmd_selftest(args):
    import tempfile
    tmp = tempfile.mkdtemp(prefix="discoveryrsi-selftest-")
    root = os.path.join(tmp, RUN_DIRNAME)
    ns = argparse.Namespace(root=root, force=False, from_example=None, name="selftest", worker="mock",
                            rounds=1, fanout=2, max_cycles=1)
    cmd_init(ns)
    task = Task.load(root)
    task.data["memory"] = {"honcho": {"enabled": False}, "llm_wiki": {"enabled": False},
                           "cognee": {"enabled": False}, "recall": {"max_chars": 0}}
    task.data["harness_replay"]["enabled"] = False
    task.save()
    from .engines import run_headless
    action = run_headless(task, worker="mock", max_steps=300, quiet=not args.verbose)
    store = RecordStore(task)
    ok = action.get("action") == "done" and len(store.nodes()) > 0
    print(json.dumps({"selftest": "PASS" if ok else "FAIL", "nodes": len(store.nodes()),
                      "dir": tmp if (args.keep or not ok) else "(removed; use --keep to inspect)"}))
    if ok and not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    if not ok:
        raise CliError("selftest failed", 2)


def build_parser():
    p = argparse.ArgumentParser(prog="discoveryrsi", description="DiscoveryRSI loop runtime for the dream-rsi plugin")
    p.add_argument("--root", help=f"path to the {RUN_DIRNAME} directory (default: discovered from cwd)")
    p.add_argument("--version", action="version", version=f"discoveryrsi {__version__}")
    sp = p.add_subparsers(dest="cmd", required=True)

    a = sp.add_parser("init", help="scaffold a .discovery-rsi run directory")
    a.add_argument("--name"); a.add_argument("--worker", choices=["claude", "codex", "kimi", "kimi-cli", "dsh", "agy", "custom", "mock"])
    a.add_argument("--rounds", type=int); a.add_argument("--fanout", type=int); a.add_argument("--max-cycles", dest="max_cycles", type=int)
    a.add_argument("--from-example", dest="from_example"); a.add_argument("--force", action="store_true")
    a.set_defaults(fn=cmd_init)

    s = sp.add_parser("step", help="advance deterministic work and print the next action")
    s.add_argument("--dry", action="store_true"); s.add_argument("--force", action="store_true")
    s.add_argument("--format", choices=["json", "prompt"], default="json")
    s.add_argument("--target", type=int, help="set target_cycles")
    s.set_defaults(fn=cmd_step)

    st = sp.add_parser("status"); st.add_argument("--brief", action="store_true"); st.set_defaults(fn=cmd_status)
    sp.add_parser("report").set_defaults(fn=cmd_report)
    sp.add_parser("credit", help="print the current hypothesis credit ledger (pure python, debug)").set_defaults(fn=cmd_credit)
    sp.add_parser("replay", help="print harness version/lineage info (debug)").set_defaults(fn=cmd_replay)
    sp.add_parser("cancel").set_defaults(fn=cmd_cancel)

    lp = sp.add_parser("loop"); lsp = lp.add_subparsers(dest="loop_cmd", required=True)
    ls = lsp.add_parser("start"); ls.add_argument("--cycles", type=int, required=True); ls.add_argument("--session-id", dest="session_id")
    lsp.add_parser("stop"); lsp.add_parser("status"); lp.set_defaults(fn=cmd_loop)

    rn = sp.add_parser("run", help="run the loop headlessly with a worker CLI (no Claude session needed)")
    rn.add_argument("--cycles", type=int, default=1)
    rn.add_argument("--worker", choices=["claude", "codex", "kimi", "kimi-cli", "dsh", "agy", "custom", "mock"])
    rn.add_argument("--model"); rn.add_argument("--max-steps", dest="max_steps", type=int, default=2000)
    rn.add_argument("--quiet", action="store_true"); rn.set_defaults(fn=cmd_run)

    es = sp.add_parser("export-sft", help="write a credit-weighted JSONL for anyone who later wants to fine-tune (we do not train)")
    es.add_argument("--out", required=True); es.add_argument("--cycle", type=int)
    es.set_defaults(fn=cmd_export_sft)

    ew = sp.add_parser("export-wiki", help="write selected hypotheses as LLM Wiki pages")
    ew.add_argument("--wiki", required=True); ew.add_argument("--top-n", dest="top_n", type=int, default=10)
    ew.add_argument("--page-type", dest="page_type", choices=["query", "thesis"], default="query",
                    help="a DiscoveryRSI hypothesis is an open question by default (query); use "
                         "thesis to file it as this project's own working hypothesis instead")
    ew.add_argument("--force", action="store_true", help="overwrite a different page already at a colliding slug")
    ew.set_defaults(fn=cmd_export_wiki)

    mp = sp.add_parser("mcp", help="run the stdio MCP server (standalone; normally merged into dream-rsi's)")
    mp.set_defaults(fn=cmd_mcp)

    se = sp.add_parser("selftest"); se.add_argument("--verbose", action="store_true"); se.add_argument("--keep", action="store_true")
    se.set_defaults(fn=cmd_selftest)
    return p


def main(argv=None) -> int:
    p = build_parser()
    args = p.parse_args(argv)
    try:
        args.fn(args)
        return 0
    except CliError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.code
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
