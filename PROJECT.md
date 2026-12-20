# Harness SIM project specification

**17 December 2026 · Working tree and study snapshot through attempt 8264**

[Study audit](STUDY_AUDIT.md) · [Priorities and acceptance tests](TODO.md) · [Operations](experiments/META.md) · [Lexicon and focused mode](LEXICON.md)

## P0 update

[Persistent investigations](LEXICON.md#persistent-investigation-and-local-edits) now support pinned or nearest-book selection, isolated helper changes, differential controls and versioned occurrence metrics. The historical snapshot below describes the rotation workflow before this update.

## December 18 update

B5 passed at attempt 8297 with a table-row continuation edit. The
[general mutation screen](LEXICON.md#bayesian-mutation-selection-across-books)
now uses Bayesian experimental design to select actions for all focused
books. It records screen outcomes and full validation separately. The
controlled comparison against other probe-selection policies is still open.

## Purpose and definition of success

Can small local models share discoveries, learn which interventions work, and solve a task within a useful budget? A reusable harness should make the next task cheaper. The current test is recovering ordered dictionary entries from anonymous EPUB structure. The existing importer and saved references provide a way to score attempts. Having a reference parser is separate from an agent independently discovering one.

1. **Engineering outcome.** Count new books passed by the team, time and tokens to first pass, and retained exact rows per hour. Preserve working code. A solve requires the entire ordered sequence of page, headword and definition triples to match.
2. **Diagnostic outcome.** Count verified counterexamples, discriminating tests and eliminated hypotheses separately. Track which later decision used each discovery.
3. **Learning outcome.** With equal budgets, does the policy beat a simple baseline on unseen cases? Measure success, regression and cost separately. A changed model weight, a new AST or a delivered SIM alone establishes none of these.
4. **Transfer outcome.** Freeze winners and replay on held-out layouts before claiming generalization. Optimizing against the same 24 references is in-sample search.

Keep the private-data boundary in [AGENTS.md](AGENTS.md). Generated programs are untrusted. Only the isolated local harness should execute them. No edits to production parsers, references or model weights follow from a win.

## System map

The key architectural fact is the branch in [meta_trial.py](meta_trial.py). A resumed study can contain several algorithms. Flags and old dashboard panels remain visible even when their update path is inactive.

- **Hello and steering** — [hello.py](hello.py), [reward.py](reward.py). Compare an answer-only prompt edit on greeting and transfer tasks. Codex CLI and Ollama adapters, timing, token consumption and accuracy. This is the original portability test.
- **Reference pipeline** — [lexicon.py](lexicon.py), auto_lexicon, linked_index, paged_text, corrections, cleanup, references and ingestion state. EPUB archive access, layout profiles, headword and definition extraction, Markdown sections, Parquet federation and lookup. See [LEXICON.md](LEXICON.md). This pipeline supplies the task, separate from agent search.
- **Single book** — parser_trial, parser_preflight, sim_trial, compare_sim, gemma_probe, trial_control and ollama_recovery. Anonymous diagnostics, isolated scoring, exploration/refinement/repair/compression prompts, shared memory, model blocks, stopping and retry controls.
- **Classic meta** — meta_trial and meta_memory. UCB over model blocks and retrieval strategies. Best, weighted, BM25, requested or absent memory. Paired prompts with and without a test report. Useful novelty is discounted by reward. Cross-book replay checks earlier candidates.
- **Function and adaptive modes** — function_edits, learning_trial and learning. Replace blocks, headword, definition, normalize, accept_page or accept_entry inside a driver. Sample checks, AST deduplication, adaptive temperature, Beta sampling over choices, candidate diversity and transfer. The helper learner skips rows without a helper.
- **Focused mode, currently selected** — [solve_mode.py](solve_mode.py). Reconstruct incumbents from the ledger, process queued replays, try structural templates, plan with evidence, write a whole parser, check and repair it, score, review and publish. Select the same loaded model for short blocks, then favor smoothed exact credit per second. There is no guaranteed specialist model per role. See the prompt map below.
- **Independent experiments** — ddpp, mutation_trial, mutation_tests, refactor14, replay_typeerrors and replay_nine. These have their own inputs and outputs. Running a lab does not automatically change focused decisions.
- **Monitoring** — experiment CLI, dashboard.py and dashboard.html. Logs, progress, coverage, generation funnel, strategy comparisons, forecasts, code contributions, sensitivity, cooperation and SIM lineage, investigations, fishbones, DOM and repair reports. Check the mode and last contributing attempt before interpreting a panel.

### What carries into focus

**Active.** Saved incumbents and scores, AST hashes for scored attempts, structural diagnostics, counted DOM, synthetic preflight, test contracts, repair library, reviewer reports, skill retrieval, per-book fishbones, global implementation issues and model reminders. A duplicate with a contract can trigger a small DPP over structural alternatives and AST transformations, followed by a bounded coder retry. This is different from DDPP token search.

**Observational.** [focused_value.py](focused_value.py) replays coder attempts with known parents. The hurdle estimator forecasts positive exact gain. A linear model uses candidate and parent AST features to estimate exact-fraction change on scored programs. The dashboard reports chronological errors after warm-up. Neither chooses an edit. The candidate AST is available only after generation.

**Dormant in focus.** Classic UCB and matched pairs, helper Thompson policy, learned helper and card weights, token-level DDPP, rewind and controlled cooperation. Historical results remain useful. A new focused row has no helper, so it cannot teach the old helper policy. Focus has a different action space and reward. Resuming with the old flags does not combine those algorithms.

### Model inventory

The five generators observed in the meta ledger are `qwen2.5-coder:7b`, `qwen3.5:4b`, `qwen3.5:9b`, `gemma4:e4b` and `robit/ornith:9b`. [sim_trial.py](sim_trial.py) defines individual choices and groups including both, qwen35, four and all. An optional local embedding model supports batched helper-card retrieval.

The separate local inventory lists embeddinggemma-2:latest, quen-3070:latest, qwen3.5:4b, qwen3.8:27b, qwen3:14b, qwen2.5-coder:14b, gemma2:latest, gemma4:latest, gemma4:26b, deepseek-r1:14b, deepseek-r1:32b, fast-coder:latest, gemma4:e4b, qwen2.5-coder:7b, qwen3-coder:30b, dicta-il/DictaLM-3.0-1.7B-Thinking:q8_0, qwen3.6:latest, gemma4:e2b, qwen3:32b and tinyllama:latest. This file omits two observed generators. It is an inventory snapshot, with no implication of availability, suitability or trial participation.

## What each agent sees and does

These are summaries of prompt construction in Solver.attempt, not transcripts. Current configuration allows two planner requests and 1,200 optional evidence units. Units estimate bytes divided by three, with tool fees. Actual model input and output tokens are logged separately. Context is rebuilt per call.

1. **Planner** — see baseline, endpoint target, counts, compact DOM, selected fishbone and previous reports. Read planning plus one supporting skill. Request evidence or drop evidence IDs. Finish with a leaf, edit and predicted check in one sentence, layout and API example. Missing plans get a generic endpoint fallback.
2. **Test author** — when a known layout is chosen, invent small HTML pages and expected rows for the hypothesis. An optional second example is sampled with probability 0.2. [plan_contract.py](plan_contract.py) checks examples against a generic mock, substitutes a standard fixture if necessary and measures the incumbent. Rows-only checks enforce the container and element types. Other layouts demand exact fixture outputs.
3. **Fast or deep coder** — implement extract(pages) as bare Python, given task, truncated context, BeautifulSoup guidance, plan, hypothesis, recent SIM, contract, incumbent prefix and optional evidence. Limits are 640 or 1,100 output tokens. Two stale visits or a long incumbent trigger deep generation. A whole function or its dependencies can be cut off in the input.
4. **Recovery and runtime specialist** — recovery.py normalizes or repairs generations. implementation.py runs synthetic checks before reference evaluation. ast_repairs.py supplies transformations. A specialist can select a named repair. Fixture failures can return a diagnosis to the coder. Every retry must pass checks again.
5. **Reviewer** — after a measured non-pass, inspect a candidate prefix, metrics and tests. Suggest a fix, alternative, split, subissue or missing evidence. Implementation errors roll back chart edits and enter defect tracking. [diagnosis.py](diagnosis.py) favors untried leaves and limits growth until a majority have trials. Leaf weights summarize observed acceptance, not posterior probabilities of mutually exclusive causes.
6. **Harness role** — request available evidence for an open complaint. A nonempty response may close it. Delivery has no independent check that the next coder used it. soup_feedback.py maintains defect reminders. This role cannot rewrite the harness autonomously.

### Skills, tools and shared memory

[skill_session.py](skill_session.py) loads Markdown skill bodies and dispatches bounded evidence requests through the solver. The planner sees some guidance automatically. Other cards can be requested. Tool calls are implemented by Python.

- [Planning](skills/planning/SKILL.md) — plan, skill, tree, dom, css, boundaries, code, previous, reports and peer. [structural.py](structural.py) and [compact_dom.py](compact_dom.py) provide anonymous paths, landmarks, repeated sibling runs, label alignment, CSS probes and relative XPath hints. Only CSS is executable.
- [SIM search](skills/sim-search/SKILL.md) — sim_search over reports, requests and reminders. Relevance, recency, success, role and recorded value influence retrieval.
- [Fishbone](skills/fishbone/SKILL.md) — fishbone, sample, add_bone, add_leaf and harness. The harness records trials on measured outcomes.
- [Test query](skills/test-query/SKILL.md) — tests and test_query for previous evidence tied to an issue.
- [BeautifulSoup](skills/beautifulsoup/SKILL.md) — API guidance, soup_tests and model-specific reminders.

**SIM lineage is a project asset.** [sim_links.py](sim_links.py) links earlier offers, retrievals, requests and outcomes. [study_cards.py](study_cards.py) trains a helper-mode card predictor using up to three recent retrievals with decayed credit. sim_portfolio and meta_memory support diversity and lexical retrieval. Focus rebuilds a different archive with observed value bonuses. It does not update that learned card predictor. Retrieval, use and causal benefit are three separate claims.

Within the private run folder, join by study and attempt ID. scores.jsonl contains metrics, parent and focused solve fields including plans, calls, requests, tests, reports and chart snapshots. Numbered code and notes files hold programs and context summaries. sim.jsonl carries events. issues/index.json, per-book Markdown and DOM JSON are current views. A notes file cannot reconstruct every exact prompt. [Operations](experiments/META.md) covers logs and resumption.

## Learning and experiments

- **Program quality** — learning.py combines key precision and recall, definition token overlap and exact F1, reserving the top score for an ordered pass. Focus instead ranks pass, exact count, recall, definition F1 and precision lexicographically. It pays model credit on accepted exact gain divided by reference size. Fishbone gain counts any rank improvement. These targets can disagree.
- **AST value** — learning.py and code_value.py use linear syntax features, edit outcomes and line attribution. Helper selection can use score-weighted diversity. Attribution describes a fitted model. It does not prove the causal effect of changing that line.
- **Hurdle** — hurdle.py smooths evaluability, gain probability and conditional gains/losses across nested groups. The helper route option can compare pessimistic gain per second with ordinary selection. All 2,904 tagged rows in this snapshot say shadow. A fully crossed hierarchical Bayesian implementation remains open.
- **Diversity** — ddpp.py tests sample, beam, DPP, walk, bucket, diverse beam, nudge, repel, spin, multi-spin and fuzz on synthetic filters. parser_tokens.py, rewind.py and repair_value.py implement bounded real-helper alternatives, constrained and boundary-aware checks and Pareto objectives. More distinct code alone has low engineering value.
- **Mutations and information** — mutation_trial.py measures per-metric sensitivity of winning programs. mutation_tests.py uses a knowledge-gradient estimate to choose surviving mutants and asks for distinguishing synthetic cases. Verified B14 examples feed refactor14.py. There is no general path from a sensitivity cell to the next focused action.
- **Cooperation** — controlled cooperate, pass and ordinary arms in helper mode, with shared memory and downstream traces. In focus, roles share a model and state. This is a cooperative workflow. A learned joint multi-agent policy with counterfactual role credit is still an objective.

## Scope still open

See [TODO.md](TODO.md) for delivery order. Original ambitions include portable SIM exchange across Codex, VS Code, DeepSeek and Ollama, quota-aware handoff, a reusable specialist harness, and an authoring UI with reorderable alternatives, preference feedback, zoom and zen mode. Diogones, narrative sketches and comics are potential transfer tasks. Keep these separate from the parser success criterion.



