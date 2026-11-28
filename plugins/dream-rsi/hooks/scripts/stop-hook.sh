#!/usr/bin/env bash
# Dream-RSI Stop hook: while a run is armed for THIS session and not finished, block the stop and
# feed back the next deterministic action (DESIGN D7, SPEC S10). Fail-open on any error. Also
# recognises an armed DiscoveryRSI run (docs/DISCOVERY-RSI.md) in the same project -- same
# protocol, driven via the `discoveryrsi` CLI instead of `dreamrsi`.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

INPUT="$(cat)"
CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null || echo "")"
HOOK_SESSION="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("session_id",""))' 2>/dev/null || echo "")"

drive_loop() {
  local cli="$1" root_env="$2" run_dir="$3" marker="$4" label="$5" cancel_cmd="$6"
  [[ -f "$marker" ]] || return 1
  local mark_session
  mark_session="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("session_id",""))' "$marker" 2>/dev/null || echo "")"
  if [[ -n "$mark_session" && -n "$HOOK_SESSION" && "$mark_session" != "$HOOK_SESSION" ]]; then
    return 1   # another session owns this loop
  fi
  local action_json action
  action_json="$(env "${root_env}=${run_dir}" "$cli" step --dry --format json 2>/dev/null)" || {
    echo "⚠️ ${label}: \`step --dry\` failed; disarming the loop (state kept)." >&2
    rm -f "$marker"; return 1; }
  action="$(printf '%s' "$action_json" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("action",""))' 2>/dev/null || echo "")"
  if [[ "$action" == "done" || -z "$action" ]]; then
    rm -f "$marker"
    echo "✅ ${label} loop finished; marker removed."
    return 1
  fi
  local prompt status
  prompt="$(env "${root_env}=${run_dir}" "$cli" step --dry --format prompt 2>/dev/null)" || return 1
  status="$(env "${root_env}=${run_dir}" "$cli" status --brief 2>/dev/null | head -c 400)"
  local reason="Continue the ${label} loop. Do not stop until \`$(basename "$cli") step\` returns action=done or the user cancels.

Status: ${status}

Next action (from \`$(basename "$cli") step --dry\`; run without --dry to perform its deterministic part):
${prompt}"
  python3 - "$reason" "$action" "$label" "$cancel_cmd" <<'PY'
import json, sys
reason, action, label, cancel_cmd = sys.argv[1:5]
print(json.dumps({"decision": "block", "reason": reason,
                  "systemMessage": f"{label} loop armed — next: {action}. {cancel_cmd} to stop."}))
PY
return 0
}

RUN_DIR="$(find_run_dir "${CWD:-.}")" || RUN_DIR=""
if [[ -n "$RUN_DIR" ]] && drive_loop "$DREAMRSI" "DREAMRSI_ROOT" "$RUN_DIR" "$RUN_DIR/loop.local.json" "🌙 Dream-RSI" "/dream-rsi:cancel"; then
  exit 0
fi

DISCOVERYRSI_RUN_DIR="$(find_discoveryrsi_run_dir "${CWD:-.}")" || DISCOVERYRSI_RUN_DIR=""
if [[ -n "$DISCOVERYRSI_RUN_DIR" ]] && drive_loop "$DISCOVERYRSI" "DISCOVERYRSI_ROOT" "$DISCOVERYRSI_RUN_DIR" "$DISCOVERYRSI_RUN_DIR/loop.local.json" "🔬 DiscoveryRSI" "/dream-rsi:discover-cancel"; then
  exit 0
fi

exit 0
