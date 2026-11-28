#!/usr/bin/env bash
# DREAMRSI_NO_MEMORY=1: never let a reachable local Honcho/LLM Wiki (plus ambient workspace env vars
# from whatever project this runs inside) write real data during tests — see dream-rsi/tests/run_tests.sh.
cd "$(dirname "$0")/.." && DREAMRSI_NO_MEMORY=1 PYTHONPATH=scripts:../dream-rsi/scripts python3 -m unittest discover -s tests -v
