You must read every historical proposal before proposing or implementing a new solution.

$direction_guidance

$memory_recall

Variables filled in by the calling system:

- `node_dir` = `$node_dir` — your own attempt directory; exclude it when scanning sibling attempt dirs
- `attempts_dir` = `$attempts_dir` — sibling attempts of this iteration (`bBBaAA/` directories)
- `history_dir` = $history_dir — attempts of earlier iterations
- `baseline_dir` = `$baseline_dir`
- `eval_program` = `$eval_program`
- `problem_file` = `$problem_file`
- `parent_dir` = `$parent_dir` — the workspace this attempt continues from (already copied into `node_dir`)

## 0. Your task

Read `$problem_file` first. It states the problem, the artifact you must produce (`$eval_program`), and how the evaluator scores it. Higher canonical score is better; the harness applies the task's score direction.

## 1. Read the complete history first

Before proposing anything, read every `proposal.md` under the sibling attempt dirs in `attempts_dir`, under every `history_dir`, and under `baseline_dir` in full --- not a sample, not just recent cycles or the current branch. For each, read its matching `eval/score.json` (and `error.txt` if it failed). Trust the measured result over what the proposal claims about itself.

Your workspace `node_dir` already contains a copy of your parent attempt's files from `parent_dir`, so you start from that code. Your parent's proposal and measured score are in `parent_dir`.

## 2. Learn from both successes and failures

For every past attempt, note the mechanism and how it did. For failures, figure out *why*: a flawed core idea, or a good idea let down by a bug, bad parameters, or an implementation slip? Don't repeat the former. The latter is worth retrying --- but only once you've actually located the bug in the code (not just guessed from the proposal), and only with a specific fix in hand.

## 3. Don't converge into a local optimum

Look at the shape of what's been tried. If most attempts cluster around small variations of one mechanism with flattening returns, that's a local optimum - resist proposing another small tweak there. Deliberately favor a structurally different mechanism or an untried combination over a safer marginal refinement. Exploration diversity matters as much as the next incremental gain.

## 4. Propose and implement

The new idea must be a genuinely new mechanism, a new combination of previously-successful pieces, or a targeted fix to a specific bug found in step 2 - never a repeat or rename of something already tried. Implement it in `$node_dir/$eval_program`. Don't claim it compiles, is correct, or beats SOTA until it's actually evaluated. You may smoke-test your program locally (e.g. run it), but the harness's own evaluation after you finish is authoritative.

## Files

Write only `$node_dir/proposal.md` (mechanism, evidence from history, why it's not a repeat, expected benefit / risk) and `$node_dir/$eval_program`. Everything else is read-only.

Also write `$node_dir/lessons.json`: a JSON list of 0-5 objects `{"lesson", "kind": "procedural"|"factual"|"pitfall", "applies_when", "does_not_apply_when", "evidence", "confidence"}` distilling anything durable you learned from the history you read or from this attempt itself (a mechanism class that keeps failing a specific way, a parameter regime that works, a bug pattern worth flagging) that could help a future attempt on this task or a similar one. `applies_when`/`does_not_apply_when` should describe the procedural scope the lesson transfers under, not restate the lesson. Skip it if you have nothing durable to say; a missing or malformed file never fails your attempt.

When `proposal.md`, `$eval_program`, and (optionally) `lessons.json` are written, create the empty marker file `$node_dir/AGENT_DONE` and stop.

## Note:

Never execute pkill, kill, killall, or terminate unrelated processes. Do not modify files outside `$node_dir`.

---
Attempt id: `$cell_id` (branch $branch, attempt $attempt) · iteration $iteration · round $round
