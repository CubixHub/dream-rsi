# Agent instructions for this repository (all harnesses)

- Use the **`typesafe-ai`** skill when working on this project: whenever a feature needs a structured
  judgment (routing, ranking, extraction, verification, classification of attempts or policies), prefer a
  TypeSafe System One question over a prompt-and-parse step. Read the live TypeSafe docs as the skill says.
- Use the **`dream-rsi`** skill for anything touching the loop, the policy API, or the run directory.
- Keep `bash plugins/dream-rsi/tests/run_tests.sh` and `plugins/dream-rsi/bin/dreamrsi selftest` green.
