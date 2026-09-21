"""dream_rsi_jev — the Dream-RSI + Jev (TypeSafe System One) variant.

Adds typed judgments as *recorded observations* and *between-round feedback*. It never injects
guidance into the discovery prompt and never runs inside a policy's ``solve()``, so replay stays
exact and prefix-only (see docs/VARIANT-JEV.md).
"""

__version__ = "0.2.0"
