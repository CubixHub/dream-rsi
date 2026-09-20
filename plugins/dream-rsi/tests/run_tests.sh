#!/usr/bin/env bash
# Run the dream_rsi unit test suite (stdlib unittest only, no pytest, no network).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PYTHONPATH=scripts python3 -m unittest discover -s tests -v
