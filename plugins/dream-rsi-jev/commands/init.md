---
name: init
description: Enable the Dream-RSI + Jev variant on the current run (wires TypeSafe System One judgments into evaluation, feedback and screening), or scaffold the rubric-judged example task.
argument-hint: "[--from-example jev-judge-task] [--screening-off]"
allowed-tools: Bash(dreamrsi-jev *), Bash(dreamrsi *), Read
---

Run `dreamrsi-jev init $ARGUMENTS` (it enables the Jev hooks in `.dream-rsi/task.json`; with
`--from-example jev-judge-task` it also scaffolds a design-note task judged by a Jev rubric). Then run
`dreamrsi-jev status` and tell the user: whether the client is real or MOCK (mock = no `TYPESAFE_API_KEY`;
judgments are deterministic placeholders), which features are on, and that speculative screening (feature 6)
is ON by default and can be turned off with `/dream-rsi-jev:toggle screening off`. The loop itself runs
unchanged: `/dream-rsi:run --iterations N`.
