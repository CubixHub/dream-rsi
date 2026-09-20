#!/usr/bin/env bash
# Dream-RSI Stop hook for Kimi Code CLI: while a run is armed for this session and unfinished, block the stop
# (exit 2) and give the next action as the continuation reason. Fail-open otherwise.
set -uo pipefail
PLUGIN_ROOT="${DREAMRSI_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
DREAMRSI="$PLUGIN_ROOT/bin/dreamrsi"
INPUT="$(cat)"
CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null || echo "")"
SID="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("session_id",""))' 2>/dev/null || echo "")"
cur="$(cd "${CWD:-.}" 2>/dev/null && pwd)" || exit 0
RUN_DIR=""
while :; do
  if [[ -f "$cur/.dream-rsi/task.json" ]]; then RUN_DIR="$cur/.dream-rsi"; break; fi
  [[ "$cur" == "/" ]] && break; cur="$(dirname "$cur")"
done
[[ -n "$RUN_DIR" && -f "$RUN_DIR/loop.local.json" ]] || exit 0
MARK_SID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("session_id",""))' "$RUN_DIR/loop.local.json" 2>/dev/null || echo "")"
[[ -z "$MARK_SID" || -z "$SID" || "$MARK_SID" == "$SID" ]] || exit 0
ACTION="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" step --dry --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("action",""))' 2>/dev/null || echo "")"
if [[ -z "$ACTION" || "$ACTION" == "done" ]]; then rm -f "$RUN_DIR/loop.local.json"; exit 0; fi
REASON="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" step --dry --format prompt 2>/dev/null)"
printf 'Continue the Dream-RSI loop (dreamrsi_step until action=done; /skill:dream-rsi for the protocol).\n%s\n' "$REASON" >&2
printf 'Continue the Dream-RSI loop (dreamrsi_step until action=done).\n%s\n' "$REASON"
exit 2
