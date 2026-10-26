---
name: discover-init
description: Scaffold a DiscoveryRSI run directory (.discovery-rsi/) in the current project — research question(s), role-prompt harness (v000), credit/replay config.
argument-hint: "[--from-example toy-research] [--name N] [--worker agy] [--rounds R] [--fanout F] [--max-cycles K]"
allowed-tools: Bash(discoveryrsi *), Read, Write, Edit, Glob, AskUserQuestion
---

# /dream-rsi:discover-init

Arguments: `$ARGUMENTS`

DiscoveryRSI (arXiv:2610.23839) is the *research-hypothesis* sibling of this plugin's Dream-RSI
loop: instead of growing a discovery tree of code artifacts, it grows a DAG of versioned research
hypotheses (claim, investigation plan, decision criteria, alternative explanations), scored by
blinded pairwise Critique + ancestor-aware Progress, credited via Appendix B's TrueSkill-style
model, and periodically self-improves its own role-prompt set via harness replay.

1. If `--from-example toy-research` is present, run `discoveryrsi init --from-example toy-research
   $ARGUMENTS` and show the printed summary. Done.
2. Otherwise run `discoveryrsi init $ARGUMENTS`. This writes `.discovery-rsi/task.json` and a
   `question.md` template.
3. Help the user fill in `question.md` (one research question per line — what is worth asking,
   given what evidence/constraints already exist). If they have not described their research
   area, ask one question: what evidence/data/constraints exist, and what decision would a good
   answer change.
4. Explain the knobs briefly: `rounds` (Lead→Generation/Evolution→Critique→Progress rounds per
   cycle), `fanout` (hypotheses proposed per round), `critique_pairs`, `max_cycles` (rediscovery
   cycles), `select_top_n` (hypotheses compiled per cycle), `roles.*.model` (default worker/model
   is Antigravity CLI `agy`: lead/critique/progress/compiler on `gemini-4-argon-high`,
   generation/evolution on `gemini-3.8-flash-high` — override per role or via `--worker`),
   `harness_replay.enabled` (role-prompt self-improvement; off disables Section 3.4 entirely).
5. Finish with: "Run `/dream-rsi:discover-run --cycles N` to start." Do not start the loop here.
