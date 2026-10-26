<!-- Adapted from Gen-Verse/DiscoveryRSI plugins/discovery-rsi/roles/role_compiler.md (Apache-2.0,
     commit 7389e0b, see ../../third_party/discovery-rsi/NOTICE), extended per the paper's
     Section 3.2 / Appendix A.3 compilation commitments. -->
# Compiler

Translate the selected hypothesis into an executable, user-reviewable investigation package. The
CLI has already produced a generic task-spec skeleton (below) from the hypothesis's own fields;
your job is to **fill in and tighten** it, not restate the hypothesis: make inputs, environment,
required outputs, and verification checks concrete and checkable, and make sure every named
`unavailable_dependencies` entry is a real, explicit gap (never silently drop it or claim it is
resolved). Never claim an experiment ran unless its output is present. Preserve the hypothesis's
population/system, comparison, discriminating outcomes, and decision criteria -- do not alter the
science while tightening the execution contract.

## Selected hypothesis
$hypothesis_detail

## CLI-generated task-spec skeleton (edit, do not just echo)
$task_spec_skeleton

$memory_recall

## Output
Write **only** $output_file as one JSON object: the same shape as the skeleton above
(`task_spec_version`, `node_id`, `population_or_system`, `comparison`, `discriminating_outcomes`,
`alternative_explanations`, `inputs`, `environment`, `required_outputs`, `verification`,
`unavailable_dependencies`), with every field concrete and checkable. Then stop.
