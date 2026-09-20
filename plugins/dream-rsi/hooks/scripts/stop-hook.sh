#!/usr/bin/env bash
# Dream-RSI Stop hook: while a run is armed for THIS session and not finished, block the stop and
# feed back the next deterministic action (DESIGN D7, SPEC S10). Fail-open on any error.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

INPUT="$(cat)"
CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null || echo "")"
RUN_DIR="$(find_run_dir "${CWD:-.}")" || exit 0
MARKER="$RUN_DIR/loop.local.json"
[[ -f "$MARKER" ]] || exit 0

HOOK_SESSION="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("session_id",""))' 2>/dev/null || echo "")"
MARK_SESSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("session_id",""))' "$MARKER" 2>/dev/null || echo "")"
if [[ -n "$MARK_SESSION" && -n "$HOOK_SESSION" && "$MARK_SESSION" != "$HOOK_SESSION" ]]; then
  exit 0   # another session owns this loop
fi

# Ask the CLI what comes next without mutating state.
ACTION_JSON="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" step --dry --format json 2>/dev/null)" || {
  echo "⚠️ Dream-RSI: \`dreamrsi step --dry\` failed; disarming the loop (state kept). Run /dream-rsi:run to resume." >&2
  rm -f "$MARKER"; exit 0; }
ACTION="$(printf '%s' "$ACTION_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("action",""))' 2>/dev/null || echo "")"

if [[ "$ACTION" == "done" || -z "$ACTION" ]]; then
  rm -f "$MARKER"
  echo "✅ Dream-RSI loop finished; marker removed."
  exit 0
fi

PROMPT="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" step --dry --format prompt 2>/dev/null)" || exit 0
STATUS="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" status --brief 2>/dev/null | head -c 400)"
REASON="Continue the Dream-RSI loop (operator protocol of /dream-rsi:run). Do not stop until \`dreamrsi step\` returns action=done or the user cancels.

Status: ${STATUS}

Next action (from \`dreamrsi step --dry\`; run \`dreamrsi step\` without --dry to perform its deterministic part and get the materialized batch):
${PROMPT}"

python3 - "$REASON" "$ACTION" <<'PY'
import json, sys
reason, action = sys.argv[1], sys.argv[2]
print(json.dumps({"decision": "block", "reason": reason,
                  "systemMessage": f"🌙 Dream-RSI loop armed — next: {action}. /dream-rsi:cancel to stop."}))
PY
exit 0
