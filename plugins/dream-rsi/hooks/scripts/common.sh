#!/usr/bin/env bash
# Shared helpers for Dream-RSI hooks. Fail-open: any problem => exit 0 with no output.
PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
DREAMRSI="${PLUGIN_ROOT}/bin/dreamrsi"

# Find the .dream-rsi directory for the hook's cwd (walk up), then $CLAUDE_PROJECT_DIR.
find_run_dir() {
  local start="$1" cur
  cur="$(cd "$start" 2>/dev/null && pwd)" || return 1
  while :; do
    if [[ -f "$cur/.dream-rsi/task.json" ]]; then echo "$cur/.dream-rsi"; return 0; fi
    [[ "$cur" == "/" ]] && break
    cur="$(dirname "$cur")"
  done
  if [[ -n "${CLAUDE_PROJECT_DIR:-}" && -f "${CLAUDE_PROJECT_DIR}/.dream-rsi/task.json" ]]; then
    echo "${CLAUDE_PROJECT_DIR}/.dream-rsi"; return 0
  fi
  return 1
}

json_escape() { python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))'; }
