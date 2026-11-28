# DiscoveryRSI — a research-hypothesis loop, native to the dream-rsi plugin

Status: v0.1 (2026-10-26). Second loop type of the `dream-rsi` plugin (not a separate plugin): it
shares the plugin's state-machine style, worker command builders (`dream_rsi.workers`, including
`agy`), memory layer (Honcho + LLM Wiki), hooks, and MCP server, but grows a DAG of versioned
**research hypotheses** instead of a tree of scored code artifacts.

## 1. What it is (paper arXiv:2610.23839)

Gen-Verse, *DiscoveryRSI: Recursively Learning to Discover Valuable Hypotheses*. A hypothesis-
development loop: agent roles propose and revise research hypotheses against recorded evidence;
blinded pairwise Critique and ancestor-aware Progress assess them; a credit-optimization step
(Appendix B) turns those assessments into bounded, auditable weights over the agent trajectories
that produced them; harness replay (Section 3.4) diagnoses and, only through a matched
development-evaluation that keeps the incumbent eligible, improves the role-prompt set itself;
rediscovery (Section 3.5) applies the accepted system to fresh questions.

Public code: [Gen-Verse/DiscoveryRSI](https://github.com/Gen-Verse/DiscoveryRSI) (Apache-2.0) is a
~430-line skeleton (`Candidate`/`Episode`/`ReplayBuffer`/`DiscoveryLoop`, five one-paragraph role
files, a one-paragraph rubric) — it does not implement credit optimization, harness replay,
rediscovery, the Progress judge, or linked records. Those are implemented here, from the paper,
independently.

## 2. Paper section -> module map

| Paper | Module |
|---|---|
| §2 Definition 1 (valuable & testable hypothesis) | `records.HypothesisNode` (claim/investigation_plan/decision_criteria/alternative_explanations) |
| §3.1 research trees, linked records, roles | `records.py` (DAG + 4 append-only JSONL stores), `roles.py`, `prompts/role_*.md` |
| §3.1 blinded Critique | `roles.blind_hypothesis` + `state.py`'s critique substep (strips provenance before rendering) |
| §3.2 Harbor-task compilation | `compiler.py` (generic, pluggable JSON task spec) |
| §3.3 / Appendix B hypothesis credit optimization | `credit.py` (Eq. 8-23: pairwise Bayesian update, hypothesis weights, contributor shares, family caps, trajectory weights, objective balancing) |
| §3.4 / Appendix A.4 harness replay | `harness.py` (diagnose / propose via `harness_editor` role / accept via matched dev-eval) |
| §3.5 / Algorithm 1 rediscovery | `state.py`'s `rediscover` phase |
| Appendix C (training) | **not implemented** (see §6) — `export_sft.py` writes the credit-weighted artifact a training run would need, nothing trains on it here |
| §4 / §5 / Appendix D rubric | `prompts/rubric.md` (merged with the public repo's one-paragraph rubric) |

## 3. The loop (`discoveryrsi step`, mirrors `dreamrsi step`'s design)

One cycle (`.discovery-rsi/state.json`'s `cycle`), phases:

1. **research** — rounds of Lead -> {Generation, Evolution} -> blinded Critique -> ancestor-aware
   Progress. Each round: Lead picks up to `fanout` directions (operation + parents + assignment);
   Generation/Evolution each write one hypothesis (`records.add_node` + a `proposal` Contribution,
   plus a `coordination_decision` Contribution crediting Lead); Critique pairs are drawn from
   every hypothesis recorded so far in the cycle (not just this round) and rendered **blind**
   (`roles.blind_hypothesis` strips `history_id`/`harness`/`model`/`round`/`cycle`/`parents`, then
   scrubs known CLI-harness/model-family identifiers out of the remaining claim/plan/evidence/
   alternatives *text* to `[model]`, word-boundary matched so "agyria"/"dsharp" are never
   corrupted -- a task's own configured `agent.worker_models`/`roles.*.model` values are included
   when `blind_hypothesis` is given the task, not just the shipped defaults. Documented residual:
   a standalone proper noun that happens to equal a harness/model name verbatim -- "Claude Monet",
   "Claude Shannon", "Codex Alimentarius" -- is still scrubbed; this is an accepted trade-off
   (2026-10-26 review), since leaking which harness/model authored a hypothesis into a blinded
   Critique prompt is worse than an occasional redacted surname);
   Progress runs only on revisions (nodes with parents).
2. **compile** — `Select(G_k)` (heuristic: mean rubric score from pairwise critiques so far,
   PAPER-GAP: the paper does not specify this selection function separately from the later credit
   model) picks `select_top_n` hypotheses; Compiler fills `compiler.compile_builtin`'s skeleton
   into a concrete investigation package (`records.add_compiled`, `node.status = "compiled"`).
3. **credit** — pure Python, zero agent calls: `credit.compute_ledger` (see §4).
4. **replay** — if `harness_replay.enabled`: diagnose -> propose (`harness_editor` role) ->
   accept (matched dev-eval, see §5). Skippable per cycle (`enabled: false`) or when diagnosis
   finds nothing.
5. **rediscover** — cycle += 1, phase back to `research`, or `done` at `max_cycles`.

Like `dreamrsi step`, `discoveryrsi step` performs every deterministic action and returns exactly
one LLM action (`spawn_roles`: one agent per listed cell, all in one message, background) or
`done`/`busy`. `discoveryrsi run --worker agy|codex|kimi|...` drives the whole loop headlessly,
reusing `dream_rsi.workers.run_worker` verbatim (`engines.py`).

## 4. Hypothesis credit optimization (Appendix B), as implemented

`credit.py` implements, in order: (1) `update_ratings` — sequential Gaussian-belief updates from
every blinded pairwise outcome (Eq. 8-13, generalized to the two-sided "tie" truncation with one
`_truncated_moments` helper); (2) `hypothesis_weight` — the bounded transformation q_h (Eq. 14-17);
(3) `contributor_shares` — the Lead/production pool split alpha_ih (Eq. 18); (4)
`apply_family_caps` — local/global scientific-family budgets (Eq. 19-20); (5)
`trajectory_weights` — w_i = min(W_max, sum_h b_ih); (6) `balance_objective` — a conservative
reduction of Eq. 21's domain/group balancing (see PAPER-GAPs below). Table B.6's parameters are
`task.json`'s `credit` block, with documented defaults where the paper table is silent (beta,
sigma0). `export-sft` writes one JSONL row per (history, hypothesis) pair with positive final
credit, naming the history's recorded prompt/output files and its weights — **this plugin does
not fine-tune a model**; that is explicitly out of scope (Appendix C is training infrastructure,
not loop infrastructure).

**PAPER-GAPs** (documented at each site in `credit.py`'s module docstring too):
1. beta/sigma0 numeric defaults are not given in the paper body; we default both to `sigma_ref`
   (8.3333) so a single decisive comparison is informative without overfitting one data point.
2. Preference inference is a sequential stream of single-comparison updates, not a batched
   approximate-message-passing solve over the whole comparison graph — the paper itself allows
   this ("stored online updates ... without claiming an exact batch re-inference").
3. Rank r_h (Eq. 15) is computed over one stratum = every hypothesis rated anywhere in the run so
   far (across all cycles, since `compute_ledger` is called on the whole store, not a per-cycle
   slice), not per rubric/dataset/comparison-pool.
4. Global scientific families (Appendix B.4) reduce to local ancestry families: no cross-snapshot
   proposal-identity matching across separate runs.
5. Objective balancing (Eq. 21) treats the run as one domain *and one shared-memory group* (no
   campaign-memory/resumed-trajectory closure tracked, so every credited history falls into the
   same group) — a single `w_i / sum_k w_k` renormalization over all of them, never an inflation
   beyond w_i.

## 5. Harness replay (Section 3.4, Appendix A.4), as implemented

The "harness" (psi) is a **versioned role-prompt set**: `.discovery-rsi/harness/v<NNN>/` (v000 =
the prompts shipped with this plugin, copied in on first use; lineage kept in `harness/
lineage.json`, parents retained — the incumbent is never edited in place). `diagnose()` is pure
Python over this run's own linked records, looking for the paper's four failure modes with the
signals actually recorded: **repeated exploration** (duplicate hypotheses suppressed by
`credit._suppress_duplicates`), **failed tool use / lost artifacts** (`role_output_invalid` log
events — a role's structured output was missing or failed schema validation), and **premature
closure** (a round producing fewer hypotheses than `fanout`). `propose()` *is* an agent call (role
`harness_editor`, blinded to nothing — it sees the diagnosis and the current prompts, and is
explicitly told it is editing role prompts, not hypotheses or the coding-agent substrate);
`apply_patches` turns its structured output into a new versioned prompt set. `accept()` runs a
**matched development evaluation**: the given `run_research` callback (dependency-injected from
`engines.run_isolated_research`, not imported, to avoid a cycle with `state.py`) is invoked once
for the incumbent and once for the candidate, same dev questions, same small budget
(`harness_replay.dev_eval_*`), in isolated sub-run directories with `harness_replay` forced off
(no recursive acceptance evaluation) and real memory forced off; each is scored from its own
records via the same `credit.py` math (`harness.evaluate_metrics`). The candidate is accepted only
if it beats the incumbent on the primary metric by more than `min_improvement` — **ties keep the
incumbent**, matching the paper ("The incumbent remains eligible") and this plugin's own
Dream-RSI selection rule (`DESIGN.md` D4).

This deliberately **reuses** Dream-RSI's versioning idiom (incumbent v0 + challengers, tie ->
incumbent, lineage kept) rather than inventing a second mechanism: a role-prompt set is, from the
loop's point of view, just another artifact that gets diagnosed, revised, and accepted only if it
does not regress a matched evaluation.

## 6. What is and is not implemented

| Paper piece | Status |
|---|---|
| Definition 1 hypothesis object, linked records, DAG | implemented (`records.py`) |
| Six roles + blinding + ancestor-aware Progress | implemented (`roles.py`, `prompts/role_*.md`) |
| Investigation-package compilation | implemented, generic/pluggable (`compiler.py`) — "Harbor" generalized to a documented JSON task spec since Harbor itself is unreleased |
| Hypothesis credit optimization (Appendix B) | implemented with documented PAPER-GAPs (§4) |
| Harness replay + matched dev-eval acceptance | implemented (§5) |
| Rediscovery | implemented (`state.py`'s `rediscover` phase; "fresh" per-cycle questions reduce to re-reading `question.md`/cycling through its lines — PAPER-GAP: no fresh-question-queue mechanism) |
| Parametric training (Eq. 4, Appendix C) | **not implemented, out of scope.** `export-sft` writes the credit-weighted supervision artifact; nothing in this plugin trains a model. |
| DFM-Bench's five assessment levels (Section 4) | only "hypothesis quality" (the rubric) and "revision value" (Progress) are implemented as role judgments; development-path/run-level/contribution-family assessment are not separately implemented — the linked records (`local_family`, credit ledger) make them computable from this data, but no role or report currently produces them |
| Expert human-assessment protocol (Section 5, Appendix E) | not implemented (this is a human-review process, not loop infrastructure) |

## 7. Running it

```
discoveryrsi init --worker agy --rounds 3 --fanout 3 --max-cycles 1   # or --from-example toy-research
# edit question.md
discoveryrsi step                 # or /dream-rsi:discover-run in a Claude Code session
discoveryrsi status --brief
discoveryrsi credit                # pure-python ledger, zero agent calls
discoveryrsi export-sft --out sft.jsonl
discoveryrsi export-wiki --wiki /path/to/wiki/project --top-n 10   # --page-type thesis to file as a working thesis instead of a query (default)
```

Default worker/model: Antigravity CLI `agy` for every role (`DREAMRSI_DEFAULT_WORKER` env
overrides), lead/critique/progress/compiler/harness_editor on `gemini-4-argon-high`,
generation/evolution on `gemini-3.8-flash-high` (`task.json: agent.worker_models.agy.<role>`
overrides per role, `roles.<role>.model` is the harness-agnostic fallback). `DREAMRSI_NO_MEMORY=1`
hard-disables the memory layer, same as `dreamrsi`.

## 8. Mixed worker pool

`agent.worker` accepts everything `dream_rsi.workers.parse_worker_pool` does: a single harness
name, a comma-separated (optionally weighted `"agy:2,codex:1"`) string, a list, or a weighted
map. Pool parsing/expansion/round-robin picking (`parse_worker_pool`, `expand_pool`, `pick_worker`)
and per-harness/per-role model resolution (`resolve_model`, `agent.worker_models.<harness>.
<role>`) are `dream_rsi.workers` calls, not reimplemented. `agent.engine` gates *expansion*:
pool spreading only ever happens when `agent.engine == "headless"` (set in memory, never
persisted, by `engines.run_headless` for the duration of a headless run) — an interactive
`/dream-rsi:discover-run` session can only ever be driven by the Claude Code session itself, so
every cell is `"claude"` there, exactly like `dream_rsi.rollout.materialize_batch`'s own guard.

`state.py` assigns one harness per cell, deterministically by position within its batch (`_pick`,
mirroring `materialize_batch`'s stamping) — recomputed, never persisted, since `(pool, index)`
alone determines it. That one value is then the single source of truth for the model lookup, the
Honcho peer (`memory.py`'s `harness=` kwarg), the recorded `HypothesisNode.cli_harness` /
`Contribution.cli_harness` (distinct from the paper's own "harness" = role-prompt-set version,
`harness.py` — the two concepts share an English word and nothing else, documented wherever both
could be confused), and which CLI process actually runs (`engines.py`'s `_run_cells` just reads
`cell["harness"]`, it never re-decides). Critique additionally gets a best-effort nudge away from
either hypothesis's authoring harness (`_pick(..., avoid=(author_a, author_b))`): if the pool has
another member that avoids both, it's used; if avoidance is impossible (e.g. a 2-harness pool
where the two authors used both members between them), the plain round-robin pick is kept rather
than failing — documented, not silently approximated. `discoveryrsi report`/`status` gained a
per-harness table (contributions, accepted hypotheses, credit share) built from those two
`cli_harness` fields plus the credit ledger's `balanced` weights.

## 9. Memory: Honcho + LLM Wiki + Cognee, Claude Code surface, and testing

Honcho/LLM Wiki recall at prompt render time reuses `dream_rsi.memory`'s HTTP clients and
workspace resolution verbatim (`memory.py` only adapts query construction and peer naming to this
package's per-role shape: `{harness}-discovery-<role>` peers, mirroring `dream_rsi.memory`'s
1.5.0+ `{harness}-dream-*` scheme exactly, plus the same shared `dream-rsi-pool` peer dream_rsi
itself queries for cross-harness recall). Cognee (third backend) is reused even more directly:
`memory.render_recall_section` calls `dream_rsi.memory_cognee.render_cognee_section`/
`CogneeConfig` unmodified for recall (same subprocess protocol, same single-writer lock handling,
same `MAX_HIT_CHARS` cap, same fail-open semantics); only the *write* side differs, since
`dream_rsi.memory_cognee.start_detached_ingest` hardcodes dream-rsi's own run-shape materials —
`memory_cognee.py` reuses its lower-level pieces (`CogneeConfig`, `lock_status`,
`ingest_lock_path`, the dataset-refusal check, the exact `cognee_runner.py add-cognify` subprocess
contract) and supplies DiscoveryRSI's own materials instead: accepted hypotheses (`status in
{compiled, selected}` with positive credit weight), the credit ledger summary, and harness-replay
acceptance decisions — durable, already-synthesized text, never raw role prompts/outputs or
per-cell transcripts. Ingest triggers once, automatically, the first time a run reaches `done`
(`state.py`, guarded by `state.json`'s `cognee_ingested` flag so a later dry `step` never
re-triggers it); `write_mode` (default `end_of_run`, same as dream_rsi) gates it further.

Claude Code surface: commands `/dream-rsi:discover-{init,run,step,status,report,credit,replay,
cancel}`, agents `agents/discoveryrsi-{lead,generation,evolution,critique,progress,compiler,
harness-editor}.md`, a shared skill section in `skills/dream-rsi/SKILL.md`, and Stop/SessionStart/
PreCompact hook recognition of an armed `.discovery-rsi/` run alongside `.dream-rsi/` (same hook
files, additive). `bin/discoveryrsi-install-harness` is not separate; `agy`'s installer
(`install_harness.py`) derives the same role agents it already derives for Dream-RSI.

Tests: `tests/test_discoveryrsi_{records,roles,credit,harness,export,cli_flow,pool,cognee}.py`,
discovered by the same `bash tests/run_tests.sh` (same `PYTHONPATH=scripts`). Cover DAG/record
integrity, Critique blinding (asserts marker strings never appear in rendered prompts), credit
math (hand-computed small cases, the `w_max` cap, duplicate suppression, "no credit for ancestry
alone"), harness-replay acceptance (incumbent kept on a tie or a losing candidate), export-sft,
export-wiki (temp dir only), an end-to-end mock-worker CLI flow, mixed-pool assignment/avoidance
(`test_discoveryrsi_pool.py`, including a real-subprocess end-to-end run with fake `agy`/`codex`
binaries on `PATH`), and Cognee recall/ingest against `tests/fixtures/fake_cognee_runner.py`
(`test_discoveryrsi_cognee.py`, both hermetic under `DREAMRSI_NO_MEMORY=1` and, separately, with
memory explicitly enabled against the stub — the latter also patches `urllib.request.urlopen` to
raise on any real HTTP attempt, on top of Honcho/LLM Wiki being explicitly disabled in every
fixture, so no test here can reach a real Honcho, Cognee, or wiki endpoint).
