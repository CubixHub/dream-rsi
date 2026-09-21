#!/usr/bin/env bash
# Dream-RSI Stop hook for the Antigravity CLI (agy): while a run is armed in the workspace and unfinished,
# answer {"decision":"continue"} with the next action as the reason (hooks.md "Stop contract").
# Fail-open otherwise. Never fires inside a headless worker attempt (DREAMRSI_WORKER is set there).
set -uo pipefail
[[ -n "${DREAMRSI_WORKER:-}" ]] && exit 0
PLUGIN_ROOT="${DREAMRSI_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
DREAMRSI="$PLUGIN_ROOT/bin/dreamrsi"
INPUT="$(cat)"
read -r WS CONV REASON_KIND <<<"$(printf '%s' "$INPUT" | python3 -c '
import json, sys
d = json.load(sys.stdin)
ws = (d.get("workspacePaths") or [""])[0]
print(ws or "", d.get("conversationId", ""), d.get("terminationReason", ""))' 2>/dev/null || echo "")"
[[ "${REASON_KIND:-model_stop}" == "model_stop" || -z "${REASON_KIND:-}" ]] || exit 0
cur="$(cd "${WS:-$PWD}" 2>/dev/null && pwd)" || exit 0
RUN_DIR=""
while :; do
  if [[ -f "$cur/.dream-rsi/task.json" ]]; then RUN_DIR="$cur/.dream-rsi"; break; fi
  [[ "$cur" == "/" ]] && break; cur="$(dirname "$cur")"
done
[[ -n "$RUN_DIR" && -f "$RUN_DIR/loop.local.json" ]] || exit 0
MARK_SID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("session_id",""))' "$RUN_DIR/loop.local.json" 2>/dev/null || echo "")"
[[ -z "$MARK_SID" || -z "${CONV:-}" || "$MARK_SID" == "$CONV" ]] || exit 0
ACTION="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" step --dry --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("action",""))' 2>/dev/null || echo "")"
if [[ -z "$ACTION" || "$ACTION" == "done" ]]; then rm -f "$RUN_DIR/loop.local.json"; printf '{}'; exit 0; fi
NEXT="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" step --dry --format prompt 2>/dev/null)"
python3 - "$NEXT" "$ACTION" <<'PY'
import json, sys
nxt, action = sys.argv[1], sys.argv[2]
print(json.dumps({"decision": "continue",
                  "reason": "Continue the Dream-RSI loop: call dreamrsi_step (or `dreamrsi step --async`) and perform the action it returns, "
                            "until the action is done (next: " + action + "). Load the dream-rsi skill for the protocol.\n" + nxt}))
PY
exit 0
