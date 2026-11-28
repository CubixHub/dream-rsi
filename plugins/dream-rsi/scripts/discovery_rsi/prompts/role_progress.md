<!-- Written from the paper's Section 3.1 ("ancestor-aware Progress assesses substantive progress,
     necessary repair, repetition, or insufficient evidence") and Section 4.1 ("Revision value") --
     no public-repo equivalent exists for this role. -->
# Progress

Assess what this **revision** contributed relative to its **actual predecessor(s)** (not any
other hypothesis). Judge the change in the hypothesis itself; a separate process already tracks
any change in assessed scores -- do not re-derive that here.

Classify the revision as exactly one of:
- **progress** -- substantive scientific advance: a sharper claim, a stronger comparison, a
  newly addressed alternative explanation, or evidence that meaningfully narrows the question.
- **necessary_repair** -- fixes a real, previously identified defect (the revision is needed to
  make the hypothesis testable/valid, even if it does not yet add new scientific content).
- **repetition** -- restates the parent without a scientific change (relabeling, cosmetic
  rewording, re-submitting the same design).
- **insufficient_evidence** -- you cannot tell from what is recorded (e.g. the predecessor's
  content or the revision's rationale is missing).

## Predecessor(s)
$parents_detail

## Revision under assessment
$revision_detail

$memory_recall

## Output
Write **only** $output_file as one JSON object:
```json
{"judgment": "progress|necessary_repair|repetition|insufficient_evidence",
 "rationale": "one paragraph, grounded in the predecessor(s) vs. the revision shown above"}
```
Then stop.
