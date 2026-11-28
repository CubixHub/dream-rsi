"""discovery_rsi — DiscoveryRSI (arXiv:2610.23839) research loop, native to the dream-rsi plugin.

Adapted from, and interoperating with, the `dream_rsi` package: shares its state/log machinery
(`dream_rsi.state`), worker command builders (`dream_rsi.workers`, incl. `agy`), and memory layer
(`dream_rsi.memory` / `dream_rsi.memory_record`). Stdlib only; no LLM calls happen in this package
-- the CLI keeps state, renders role prompts, scores assessments, and selects; agents (Lead,
Generation, Evolution, Critique, Progress, Compiler) do the thinking.

Some role-prompt and rubric text is adapted from the public Gen-Verse/DiscoveryRSI repository
(Apache-2.0); see ../../third_party/discovery-rsi/NOTICE. The credit model, harness replay,
rediscovery loop, linked records and investigation-package compiler are implemented here from the
paper -- the public repo does not implement them.
"""

__version__ = "0.1.0"
