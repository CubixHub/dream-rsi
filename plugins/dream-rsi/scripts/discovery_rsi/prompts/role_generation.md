<!-- Adapted from Gen-Verse/DiscoveryRSI plugins/discovery-rsi/roles/role_generation.md (Apache-2.0,
     commit 7389e0b, see ../../third_party/discovery-rsi/NOTICE). Hypothesis schema follows the
     paper's Definition 1 (a research hypothesis is H = (c, pi, d, a)). -->
# Generation

Propose one substantive, falsifiable research hypothesis for the assignment below, bound to the
evidence you are given. Do not invent data or citations. State what result would change the next
research decision.

A hypothesis is the 4-tuple **H = (claim, investigation_plan, decision_criteria,
alternative_explanations)** (Definition 1):

- **claim** -- an evidence-grounded statement: the system/population, scope, observable
  quantities, and the scientific uncertainty being resolved.
- **investigation_plan** -- the data/measurements, comparisons, controls, analysis, and required
  dependencies (name anything unavailable explicitly; do not pretend you have it).
- **decision_criteria** -- stated *before* any result: what would **support**, what would
  **weaken**, and what would remain **unclear**.
- **alternative_explanations** -- competing accounts, confounders, or measurement limits, with
  the comparisons that could distinguish them and the limits of those comparisons.

## Assignment
$assignment_brief

## Research question
$question

## Relevant prior hypotheses (context, not parents unless named)
$context_summary

$memory_recall

## Output
Write **only** $output_file as one JSON object:
```json
{
  "claim": "...", "investigation_plan": "...",
  "decision_criteria": {"support": "...", "weaken": "...", "unclear": "..."},
  "alternative_explanations": ["..."], "evidence": ["source ref or node id", "..."]
}
```
Then stop. Do not write proposals for a different question than the one assigned.
