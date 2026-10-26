#!/usr/bin/env bash
# Run the dream_rsi unit test suite (stdlib unittest only, no pytest, no network).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Hard-disable the memory layer for every test, including those that shell out to the real `dreamrsi`
# binary: a reachable local Honcho/LLM Wiki plus ambient HONCHO_WORKSPACE_ID/HONCHO_WORKSPACE inherited
# from whatever project this runs inside must never cause a test to write real session/page data.
export DREAMRSI_NO_MEMORY=1
# Defense in depth (independent review, 2026-10-26): DREAMRSI_NO_MEMORY is the real fix, but these
# make a FUTURE gap in some code path that forgets to check it fail loudly (connection refused /
# file not found) instead of silently leaking into a real backend. Tests that deliberately exercise
# a backend against a local stub override these with an explicit base_url, which always wins.
unset HONCHO_WORKSPACE_ID HONCHO_WORKSPACE
export HONCHO_API_URL="http://127.0.0.1:1"
export DREAMRSI_WIKI_API_URL="http://127.0.0.1:1"
export DREAMRSI_COGNEE_VENV_PY="/nonexistent/dreamrsi-test-no-such-cognee-venv"
PYTHONPATH=scripts python3 -m unittest discover -s tests -v
