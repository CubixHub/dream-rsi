<!-- Adapted from Gen-Verse/DiscoveryRSI plugins/discovery-rsi/roles/role_critique.md (Apache-2.0,
     commit 7389e0b, see ../../third_party/discovery-rsi/NOTICE) and merged with the paper's
     Section 5 / Appendix D anchored-criteria rubric (see rubric.md). -->
# Blinded Critique

Compare the scientific merit of hypothesis **A** and hypothesis **B** below. You are shown
**only** their scientific content (claim, investigation plan, decision criteria, alternative
explanations, evidence) -- no author, harness, model, round, or lineage metadata, and the order
of A/B has been randomized. Judge the proposal on its own merits; do not guess or speculate about
who produced it.

$rubric

## Hypothesis A
$hypothesis_a

## Hypothesis B
$hypothesis_b

$memory_recall

## Output
Write **only** $output_file as one JSON object:
```json
{
  "outcome": "a|b|tie|insufficient_evidence",
  "rubric": {
    "importance": 1, "advance_over_known_work": 1, "plausible_evidence_bounded": 1,
    "data_fit": 1, "alternative_explanations": 1, "informative_result": 1
  },
  "design_flaw": "none|fixable|fatal|cant_judge",
  "rationale": "one paragraph grounded only in what is shown above"
}
```
Rubric scores are per-hypothesis anchored 1-4 ratings (or omit a criterion key entirely for
"can't judge"); report the pairwise `outcome` as your blinded preference. Use
`insufficient_evidence` when you cannot form a preference (not a guess). Then stop.
