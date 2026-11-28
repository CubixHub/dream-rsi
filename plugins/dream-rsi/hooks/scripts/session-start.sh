#!/usr/bin/env bash
# Inject Dream-RSI run status as context when a session starts/resumes in a project with a run.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
INPUT="$(cat)"
CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null || echo "")"
RUN_DIR="$(find_run_dir "${CWD:-.}")" || exit 0
BRIEF="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" status --brief 2>/dev/null)" || exit 0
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
python3 - "$CTX" <<'PY'
import json, sys
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": sys.argv[1]}}))
PY
exit 0
