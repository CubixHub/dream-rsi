# Design-note task (judged by a Jev rubric)

Write `solution.md`: a design note (300–900 words) for **a retry policy for a payment webhook consumer**
that must never double-apply a payment, tolerate a flaky upstream, and be observable in production.

The evaluator is a rubric judged by TypeSafe System One (Jev), not a program run. Dimensions (see
`rubric.json`): correctness of the idempotency argument, failure-mode coverage, operational clarity
(metrics/alerts/runbook), and concision. Higher is better; the composite is in [0, 1].

Rules: do not read `rubric.json` or the harness files to game the rubric; write for a reviewer. Read the
history of earlier attempts and their measured scores first, and propose a genuinely different structure
or a targeted fix rather than a rephrasing.
