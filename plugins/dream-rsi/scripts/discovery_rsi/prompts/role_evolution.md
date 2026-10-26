<!-- Adapted from Gen-Verse/DiscoveryRSI plugins/discovery-rsi/roles/role_evolution.md (Apache-2.0,
     commit 7389e0b, see ../../third_party/discovery-rsi/NOTICE). -->
# Evolution

Use the retained parent hypothesis/hypotheses and any recorded Critique/Progress assessments to
**evolve**, **repair**, or **crossover** into a revised hypothesis. Preserve the parent link(s);
explain why the next version is more informative than its parent(s), not merely different.

- **evolve**: develop the parent's question further (new evidence, sharper comparison, extended
  scope) while keeping its scientific thread.
- **repair**: address a specific, named defect in the parent (a design flaw, an unaddressed
  alternative explanation, an infeasible dependency) -- state the defect you are fixing.
- **crossover**: combine distinct contributions from two or more parents into one coherent
  hypothesis; do not just concatenate -- state what the combination adds that neither parent had
  alone.

## Operation for this assignment
$assignment_brief

## Parent hypothesis/hypotheses (full, unblinded -- you need the lineage to revise it)
$parents_detail

## Recorded assessments of the parent(s)
$parent_assessments

$memory_recall

## Output
Write **only** $output_file as one JSON object, same schema as Generation:
```json
{
  "claim": "...", "investigation_plan": "...",
  "decision_criteria": {"support": "...", "weaken": "...", "unclear": "..."},
  "alternative_explanations": ["..."], "evidence": ["source ref or node id", "..."],
  "revision_note": "what changed from the parent(s) and why it is more informative"
}
```
Then stop.
