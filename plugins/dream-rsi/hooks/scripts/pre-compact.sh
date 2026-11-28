#!/usr/bin/env bash
# Before compaction, restate the run status so the post-compaction context continues correctly.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
INPUT="$(cat)"
CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null || echo "")"
RUN_DIR="$(find_run_dir "${CWD:-.}")" || RUN_DIR=""
CTX=""
if [[ -n "$RUN_DIR" ]]; then
  BRIEF="$(DREAMRSI_ROOT="$RUN_DIR" "$DREAMRSI" status --brief 2>/dev/null)" || BRIEF=""
  ARMED="not armed"; [[ -f "$RUN_DIR/loop.local.json" ]] && ARMED="armed"
  CTX="Dream-RSI run in progress at ${RUN_DIR} (loop ${ARMED}). ${BRIEF} After compaction: run \`dreamrsi step\` and follow the operator protocol in /dream-rsi:run; all state is on disk."
fi
DRUN_DIR="$(find_discoveryrsi_run_dir "${CWD:-.}")" || DRUN_DIR=""
if [[ -n "$DRUN_DIR" ]]; then
  DBRIEF="$(DISCOVERYRSI_ROOT="$DRUN_DIR" "$DISCOVERYRSI" status --brief 2>/dev/null)" || DBRIEF=""
  DARMED="not armed"; [[ -f "$DRUN_DIR/loop.local.json" ]] && DARMED="armed"
  DCTX="DiscoveryRSI run in progress at ${DRUN_DIR} (loop ${DARMED}). ${DBRIEF} After compaction: run \`discoveryrsi step\` and follow /dream-rsi:discover-run; all state is on disk."
  CTX="${CTX}${CTX:+ }${DCTX}"
fi
[[ -n "$CTX" ]] || exit 0
python3 - "$CTX" <<'PY'
import json, sys
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreCompact", "additionalContext": sys.argv[1]}}))
PY
exit 0
