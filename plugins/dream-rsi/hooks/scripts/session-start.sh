#!/usr/bin/env bash
# Inject Dream-RSI run status as context when a session starts/resumes in a project with a run.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
INPUT="$(cat)"
CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null || echo "")"
RUN_DIR="$(find_run_dir "${CWD:-.}")" || RUN_DIR=""
CTX=""
if [[ -n "$RUN_DIR" ]]; then
  BRIEF="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" status --brief 2>/dev/null)" || BRIEF=""
  ARMED="not armed"
  [[ -f "$RUN_DIR/loop.local.json" ]] && ARMED="ARMED (loop.local.json present; /dream-rsi:cancel disarms)"
  MEM="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" memory check 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    h, w = d["honcho"], d["llm_wiki"]
    proj = (w.get("project") or {}).get("path") if w.get("project") else None
    print(f"Memory: Honcho workspace={h[\"workspace\"]!r} session={h[\"session_id\"]!r} "
          f"({\"reachable\" if h[\"reachable\"] else \"unreachable\"}); "
          f"LLM Wiki project={proj!r} ({\"registered\" if (w.get(\"project\") or {}).get(\"registered\") else \"not registered/found\"}).")
except Exception:
    pass
' 2>/dev/null)" || true
  CTX="Dream-RSI plugin: this project has a run at ${RUN_DIR}. ${BRIEF} Loop marker: ${ARMED} ${MEM} Commands: /dream-rsi:run, /dream-rsi:status, /dream-rsi:report, /dream-rsi:cancel; CLI: dreamrsi step."
fi
DRUN_DIR="$(find_discoveryrsi_run_dir "${CWD:-.}")" || DRUN_DIR=""
if [[ -n "$DRUN_DIR" ]]; then
  DBRIEF="$(DISCOVERYRSI_ROOT="$DRUN_DIR" "$DISCOVERYRSI" status --brief 2>/dev/null)" || DBRIEF=""
  DARMED="not armed"
  [[ -f "$DRUN_DIR/loop.local.json" ]] && DARMED="ARMED (loop.local.json present; /dream-rsi:discover-cancel disarms)"
  DCTX="DiscoveryRSI loop: this project has a run at ${DRUN_DIR}. ${DBRIEF} Loop marker: ${DARMED} Commands: /dream-rsi:discover-run, /dream-rsi:discover-status, /dream-rsi:discover-report, /dream-rsi:discover-cancel; CLI: discoveryrsi step."
  CTX="${CTX}${CTX:+ }${DCTX}"
fi
[[ -n "$CTX" ]] || exit 0
python3 - "$CTX" <<'PY'
import json, sys
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": sys.argv[1]}}))
PY
exit 0
