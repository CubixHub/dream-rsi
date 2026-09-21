#!/usr/bin/env bash
cd "$(dirname "$0")/.." && PYTHONPATH=scripts:../dream-rsi/scripts python3 -m unittest discover -s tests -v
