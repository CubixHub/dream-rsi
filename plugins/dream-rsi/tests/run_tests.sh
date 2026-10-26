#!/usr/bin/env bash
# Run the dream_rsi unit test suite (stdlib unittest only, no pytest, no network).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Hard-disable the memory layer for every test, including those that shell out to the real `dreamrsi`
# binary: a reachable local Honcho/LLM Wiki plus ambient HONCHO_WORKSPACE_ID/HONCHO_WORKSPACE inherited
# from whatever project this runs inside must never cause a test to write real session/page data.
export DREAMRSI_NO_MEMORY=1
PYTHONPATH=scripts python3 -m unittest discover -s tests -v
