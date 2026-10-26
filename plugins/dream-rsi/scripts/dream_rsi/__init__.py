"""dream_rsi — Dream-RSI (arXiv:2609.14858) orchestration runtime for Claude Code.

Stdlib only. The package is the deterministic half of the loop: discovery trees, the
replay simulator, Equation 1 scoring, the online stepper, the offline dreaming state
machine and the CLI. All LLM work (discovery agents, the policy-development agent) is
performed by the Claude Code session that drives ``dreamrsi step``.
"""

__version__ = "1.5.0"

ROOT_ID = "r"
