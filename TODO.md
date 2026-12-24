# Harness SIM priorities

## Runtime migration — active work

- [x] **Create the plugin runtime foundation.** `Context`, lifecycle handles,
  string-based loading, hot-swap, `run_agent`, and manifest loading.
- [x] **Migrate BAML contracts.** Validate structured responses locally after
  provider generation; begin with harness edit proposals.
- [x] **Centralize agent runtime construction.** Reuse `Context.for_agent()` so
  roles do not rebuild provider and contract setup independently.
- [x] **Freeze compatibility tests.** Preserve the existing CLI, JSONL ledgers,
  replay behavior, and one synthetic end-to-end run during migration.
- [x] **Migrate structured contracts.** Planner, test-spec, reviewer,
  fishbone-update, and SIM-request contracts are registered and validated at
  their active role/artifact boundaries. Follow-up fishbone and harness
  requests are stored as typed records in the solver card.
- [x] **Migrate deterministic tools.** Wrap Bash, preflight, structural,
  evidence, and compact-DOM adapters; focused-mode calls now use plugins.
  Fishbone and skill calls are also routed through plugins, and remaining DOM/CSS
  probes stay allowlisted.
- [x] **Migrate roles.** Focused-mode calls now use the role-aware
  `RolePlugin`, which derives budgets, temperatures, thinking, structured
  validation, and tool allowlists from the centralized role registry. Named
  planner, tester, reviewer, and repair contracts remain explicit, and role
  call traces record their tool allowlists.
- [x] **Externalize runtime policy values.** `harness.runtime.yaml` now holds
  role budgets/temperatures and BAML retry values; schema validation and
  `--runtime-config` per-experiment selection are now available before enabling
  live edits. Contract-failure attempts, token totals, and retry time are now
  recorded for policy cost accounting.
- [x] **Migrate repair safety.** Typed `RepairEpisode` lifecycle added for
  test-first repair, validation, canary, promotion, rollback, and retry; wire
  existing patch-agent execution is now routed through `RepairSafetyPlugin`.
- [x] **Migrate policies.** `PolicyState`, `PolicyAction`, and `PolicyOutcome`
  provide a replayable action/state boundary. `PolicyPlugin` adapts the
  graceful hopper to it while preserving the existing choose/observe API and
  recording policy version, state, action, probability placeholder, and outcome.
- [x] **Fast handoff routing.** Use `--handoff-model` for a small local Qwen or
  CodeGemma model. Active handoff now writes a control request and returns
  immediately; the running study applies the model switch at its next attempt
  boundary without dashboard startup or ledger replay.
- [x] **Migrate orchestration boundary.** `EpisodeCoordinator` now owns typed
  event forwarding and atomic episode checkpoints; focused solver calls and
  completed attempts use the plugin while preserving existing ledgers and
  resume behavior. Larger solver decomposition remains a later refactor.
- [x] **Migrate observability.** The dashboard consumes a bounded typed runtime
  event tail with freshness, producer, numerator, denominator, and clickable
  source-attempt links; the raw event ledger remains available in each run.
- [ ] **Postpone until the runtime is stable.** PettingZoo, deep RL, token DDPP,
  Terminal-Bench, external-provider adapters, authoring UI, and EPUB internals.

Migration rule: preserve the existing CLI and ledgers at every stage; move one
boundary at a time and require replay plus synthetic tests before changing the
long-running experiment.

- [x] BAML failure recovery --> actions to use when BAML contract is broken by LLM
  -   [x] recover using a default value is possible (opt-in only)
  -   [x] retry with exponential backoff and a strict correction prompt
  -   [x] disclose remaining context/evidence budget on retry
  -   [x] record contract-failure cost and feed it into the policy reward

---


## Ranked backlog after the runtime migration

The migration work is complete. Remaining work is ranked by its ability to
produce a reliable parser win; historical notes remain below unchanged.

### P0 — unblock reliable progress

- [x] Duplicate-AST circuit breaker: cache recent actions and ASTs, force a
  state-changing prompt after repeats, and cap uninformative turns.
- [x] Release gate: run the synthetic compatibility suite and one short
  real-book smoke run after every harness change; stale dashboards and exits are
  blockers. `release_gate.py` requires an explicit smoke command, checks its
  exit status, and rejects missing, incomplete, interrupted, stopped, or still
  warming dashboard artifacts.
- [ ] Solve the current queue: focus the nearest verified candidate, then give
  bounded diagnostic slots to B1/B12, B15, and B22. Do not add strategy arms
  until a third book is solved and explained.

### P1 — make learning change a decision

- [x] Separate coder learning from harness learning with distinct agents,
  rewards, ledgers, and rollback decisions. Coder attempts now append to
  `coder-learning.jsonl`; harness interventions append to
  `harness-learning.jsonl`, with idempotent event IDs and explicit
  promotion/rollback status.
- [x] Measure interventions with before/after cohorts, cost, parser gain,
  diagnostic gain, regression risk, and rollback; expose these in the dashboard.
  Harness intervention records now carry the measurement schema and bounded
  dashboard summaries; post-intervention cohorts remain explicit until a
  resumed run supplies them.
- [x] Make SIM lineage actionable from author through retrieval, prompt,
  adopted edit, test, and later gain; run a matched withholding trial.
  `sim_links.lineage()` now emits actionable chains and an explicitly labeled
  delivered-vs-withheld report. Synthetic matched trials are descriptive only
  (`causal_claim=false`) until randomized propensities are available.
- [ ] Improve and calibrate value-function features and targets on held-out
  synthetic faults before using predictions for selection.
- [ ] Run one Bayesian design trial against cheapest-first and random probes on
  matched fixtures.
- [ ] Consolidate the dashboard into Solve, Investigation, Learning,
  Cooperation, and Archive tabs.
- [ ] add a project map for harness improvement agent so it can directly locate components and understand their responsibilities and relationship
- [ ] add yaml like headers to code file for metadata and structured information that can be read without loading the full file using head or grep.



### P2 — cheap learning experiments

- [ ] Freeze a benchmark ladder of DDPP masks and parser microtasks.
- [ ] Compare nearest-solve, contextual bandit, pooled Beta, and hurdle policies
  on held-out fixtures.
- [ ] Test delayed credit and cooperation with no-SIM, one-agent, and explicit
  planner/coder/reviewer ablations under equal budgets.
- [ ] Verify transfer on unseen layouts, separately reporting adaptation cost and
  regressions.

### P3 — postponed portability

- [ ] Terminal-Bench 2.1 training / Terminal-Bench 4 evaluation.
- [ ] PettingZoo/Docker environments for reusable EPUB tasks.
- [ ] SIM adapters for Ollama, Codex CLI, VS Code, and DeepSeek.
- [ ] Authoring card UI and steering/version history.

## Historical backlog (preserved)

- [ ] Duplicate AST (How to solve it) each duplicate AST wastes explorations steps and it is very likely due to one of the technical issues outlined below.
  -  [ ] understand the problem via its own fishbone.
    - [ ] Adjust Inference & Sampling Parameters  
      - [ ] increase model repeat_penalty in API payload
      - [ ] repeat_last_n: Increase the lookback window to 256 or 512 so the model penalizes repetitions across larger blocks of code or tool calls, not just the last few words
      - [ ] Adjust temperature and min_p If your temperature is at 0.0 (greedy decoding), a deterministic model hitting a familiar state will take the exact same step forever. Raise temperature slightly to 0.2 – 0.4 and set min_p to 0.05 to allow the model to escape repetitive probability traps without hallucinating
      - [ ] Verify stop tokens: Ensure your chat template's stop tokens (e.g., <|im_end|>, <|eot_id|>, or tool-call closing tags) are properly configured in your Modelfile/API call. Missing stop tokens often cause a model to generate its own turn and then immediately simulate the user's or tool's turn identically.    
    - [ ] Add a Circuit Breaker to Your Harness Loop
      - [ ] Hash recent tool calls: Store a hash of (tool_name, serialized_arguments) for the last 3–5 turns. If the current turn produces an identical hash to a previous turn, intercept it before execution.
      - [ ]  Inject a state-change prompt: When a duplicate action is caught, append a system or tool message forcing a pivot:"System Warning: You have already executed this exact action with these arguments and received the same result. Do not repeat it. Analyze why the previous attempt did not resolve the task and try a different approach."
      - [ ] Set a max_steps limit: Enforce a hard cap on consecutive tool-calling iterations (e.g., 10–15 steps) before yielding control back to the user
    - [ ] Fix Context Window & History Bloat
      - [ ] Check num_ctx truncation: Ollama defaults to a small context window (often 2048 or 4096 tokens) unless explicitly overridden in the API request (options: {"num_ctx": 32768}) or Modelfile. When the conversation exceeds num_ctx, Ollama silently drops the earliest tokens—often wiping out your system prompt and tool definitions, leaving the model to endlessly mimic the few recent turns left in its buffer.
    - [ ] Prune redundant tool outputs: If a tool outputs massive stack traces or file dumps repeatedly, truncate older tool results in the message history (e.g., replacing them with [Output truncated for brevity]) so the attention mechanism doesn't over-attend to repetitive patterns
  -  [ ] it would be better if the coder could have some indication of what code has been tried so it can avoid redundant attempts e.g. provide agents with feedback on duplicate AST and the demerits of wasting tokens - e.g. a trie structure with one example per AST within it. the trie could also indicate the reward for each item.
  -  [ ] understand how current prompts under-specifies the requested code improvement...
  -  [ ] suggest possible resolutions or refactorings
  -  [ ] request refactor of specific code segments/lines using comments with steering
    -  [ ] e.g. add feedback with waterfall from fuzz testing to identify where the best intervention points are given current progress
    -  [ ] suggest improving one or two specifically related code segments possibly in two functions.

- [ ] Betty-Boop: a Contextual bandit for optimzing agent contexts
  -  [ ] use Bayesian betting to maximize the probability of task completion/progress while minimizing token economy—a constrained MDP. 
  -  [ ] This is tabular and so could benefit from linear function approximation to support generalization across tasks and resources.
  -  [ ] Resources can be skill, last sim, error message, probe response. 
  -  [ ] Task similarity should be considered when generalizing across tasks and resources.
  -  [ ] There is a cost for input but it should be a soft constraint so long as we have enough output token for the agent.
  -  [ ] We should have a variables for remaining context and check it against the expected token needed to complete.
  -  [ ] TODO: I made this up so let me know if there is prior art that I should be aware of.

- [ ] refactor env
    [ ] to use petting zoo AECEnv for the multi-agent environment with docker sandbox for agent code execution.
    [ ] migrate the epubs as reusable environments in a petting zoo AECEnv so we can easily integrate them into the multi-agent setup. also to avoid most of the setup costs

- [ ] I think we must make the project much more agent friendly 
    1. [ ] change the architecture so as to reduce token consumption. 
    2. [ ] introduce an execution entry point that agents can investigate from.
    3. [ ] support conditional loading via inspection of header metadata  -- i.e. support a grep "---\n\n*\n\n---" pattern to extract and evaluate header to determine if the content should be loaded 
    3. ~~[ ] create a unified interface for the agents and a parent class.~~ *(Context and RolePlugin provide this boundary.)*
    4. ~~[ ] implement BAML (boundary-aware markup language) to ensure LLM output conforms to requested boundaries.~~ *(implemented in the runtime migration)*
    5. ~~[ ] structure reusable RL components to support swapping out their algorithms and policies easily.~~ *(the shared policy boundary is implemented; richer RL remains P2)*
    6. Context engineering This is a hard requirements for paid agents but a preferred practice for unpaid agents as well.
    6. [ ] many long running processes (like SIM message generation) create unbounded token streams. As such they should be excluded from flooding into LLM context. Yet they contain valuable information that may be needed later for debugging, evaluation or policy learning. Thus such information must be hidden and accessed via metered "tooling". (sampling, filtering, search, summarization, compacting, CoreSet creation.) 
    7. [ ] Where there are both paid and unpaid LLM in the system, we require that unbounded information streams not be inaccessible to paid agents, they should be preprocessed by a local unpaid model and the resulting token bounded summary be made available to the paid agents. This can include up to three samples - if requested for the purpose of generating code to access/process it.

- [ ] We should support agent specialization. 
    1. [ ] Lets start by adding rl-glue like interface support for our agents and harness.
        1. [ ] Add rl-glue as a dependency and ensure it is properly integrated into the project.
        2. [ ] Refactor the agents with the necessary hooks and interfaces to connect our agents to the rl-glue framework.
        3. [ ] Extend BaselineAgent with LLM-based decision making capabilities.
        
    2. [ ] Steering: it can read user input access chat history compact it. Route the relevant information to the appropriate agents or components for further processing, and monitor their SIM messages and update the user as to the current state and progress regarding their steering recommendations.
       - [ ] the gains in harness improvement compound over time by responding to feedback. 
       - Agents are often unable to perform the requested actions with the given state (i.e. they see incomplete or limited context.)
      If they raise an issue the harness improvement agent should respond to remedy the situation.
         by providing additional context, guidance, or corrective actions to enable the agent to successfully perform the requested actions.
     - [ ] Each capability should be inspecteble in the monitoring dashboard - to provide visibility into its current state, performance, and any issues encountered.

[Project specification](PROJECT.md) · [Evidence and book queue](STUDY_AUDIT.md)

**Next milestone — solve a third book and show exactly why it worked.** Start with B5, then B23. Keep a separate diagnosis queue for low-coverage books. [Run the P0 investigation](LEXICON.md#persistent-investigation-and-local-edits). P0 is implemented and checked on synthetic examples. Confirmation on the four real B5 cases remains open.

## P0 · Trust the result and protect working parsers

- [x] **Verify the evaluator.** Add synthetic homonyms, repeated identical triples, reordered senses, duplicate extras, page offsets and whitespace. Expose distinct-key recall with a distinct denominator and occurrence precision/recall with multiset denominators. Compare definitions after pairing identical triples first. A perfect ordered replay must score one on all applicable match rates. Version formulas and label legacy rows.
- [x] **Prove the harness can recover a known fix.** Feed a seeded four-definition defect and a known repair through planner, fixture, deduplication, worker, score, acceptance, resume and dashboard. Include one valid fix that fails an irrelevant mock. Repeat with a wrong repair. If the known fix cannot win, diagnose the harness before spending model time.
- [x] **Make focus persistent.** Support explicit pinning and automatic nearest-solve selection. Prioritize few remaining rows, few extras, stable key order and actionable evidence. B5 should outrank B23. Persist the current investigation and budget through resume. Test with six or more prior visits. Record a reason for switching. Keep rotation as a separate policy.
- [x] **Give the coder the failure.** Generate anonymous signatures for the four B5 mismatches with matched passing neighbors. Include the full implicated function, dependency signatures and a falsifiable prediction. Allow abstention and a targeted probe. Check the reference convention before assuming a parser fault.
- [x] **Edit locally.** Restore helper or bounded AST replacement inside focused mode. Leave unrelated code byte-identical. Require the focused examples, passing controls and full ordered evaluation before promotion. Log new, lost and retained triples separately. Protect correct endpoints. Retain the parent on regression.
- [x] **Audit test gates.** Always enforce safety, API and output contracts. Separate verified regressions from proposed behavior. A mock-compatible example needs a book-specific structural witness before it can veto a candidate. Measure false rejection against seeded good patches. Reject vacuous tests that also pass an empty or constant parser when the fixture requires rows.
- [x] **Break repeated failures.** Cache deterministic rejects by book, source version, parent, normalized program, fixture and evaluator version. Do not cache transient worker errors as program faults. Track behavioral signatures on probes. On recurrence change the evidence, target or operation. After three uninformative tries, stop that branch and record the next diagnostic question. Never equate probe agreement with full program equivalence.
- [x] **Expose the decision path.** For each mode list enabled, observational, suspended and unavailable capabilities with last update and consumer. Save bounded, anonymous prompt sections, truncation flags, schema version, chosen action, evidence IDs, rejection and promotion reasons. Fix planner complaint schema and outdated CSS guidance. Verify that a seeded SIM recommendation reaches the coder and appears in the resulting trace.

**First budget.** One B5 investigation, up to 12 measured edits or 30 minutes, whichever comes first. Count time spent on rejected attempts. Stop earlier on a solve or a broken control. On expiry deliver a clustered residual, best patch, rejected causes and next probe. A longer run requires a new discriminating observation.

## P1 · Make learning change a decision

- [ ] **Separate coder learning from harness learning.** Treat parser improvement and environment improvement as different agents, rewards and ledgers. A coder review may report a code defect; a harness review must decide whether the prompt, tool access, SIM retrieval, model routing, tests or context budget should change. Do not count a stored complaint as harness learning until an intervention is applied, evaluated and either accepted or rolled back.
- [x] **Build a durable harness-feedback inbox.** Complaints and requests now
  become deduplicated cards with source attempt, book/model/role, repetition
  count, priority, and status in `harness-feedback.jsonl`; repeated requests
  are promoted to high priority and survive restarts.
- [ ] **Make harness interventions measurable.** For every environment change record before/after cohorts, cost, parser gain, diagnostic gain, regression risk and rollback state. Add dashboard views for unread requests, acted-on requests, outstanding requests and interventions that improved later attempts.
- [x] **Add sticky model hopping (secondary).** `StickyHopper` uses discounted Thompson posteriors (30-use half-life by default), minimum dwell, explicit switching-time cost and a sampled advantage margin. It selects one model sequentially for solver and harness use, checkpoints anonymous policy state every 20 observations, and has matched synthetic coverage against the graceful hopper.
- [x] **Restore a shared action interface.** `PolicyState`, `PolicyAction`, and
  `PolicyOutcome` record state, available actions, chosen action, policy
  version, parent, and outcome. Learned policy comparisons remain P2.
- [ ] **Improve features and targets.** Use failure cluster, DOM path coverage, sibling transitions, changed helper, execution coverage, distance to first differing output, previous failures and surviving tests. Predict validity, gain given validity, gain magnitude, regression risk and cost separately. Distinguish features available before generation from those available for ranking drafts. Check calibration, positive-case ranking and gain per hour against rolling, zero-recovery and fixed local-edit baselines.
- [ ] **Use mutation evidence.** Treat a reproducible metric drop from an isolated mutation as evidence of sensitivity. Test whether it identifies the right edit site on hidden seeded faults. Credit useful tests for detecting regressions early. Keep diagnostic utility, accepted engineering gain and cost in separate records.
- [ ] **Run a Bayesian design trial.** For each hypothesis specify what observation favors it and what decision would change. Compare expected improvement in the next decision per second with cheapest-first and random probes on matched fixtures. Log prior, prediction, observation, posterior and changed action. A surprising result alone earns no engineering reward.
- [ ] **Make SIM lineage actionable.** Join author, request, retrieval, actual prompt inclusion, adopted edit, test and later gain. Reconnect delayed card credit in focus. Randomly withhold eligible advice on matched toy trials to estimate benefit. Keep safety instructions unconditional. Measure delivery and resolution separately.
- [ ] **Clean up the dashboard.** Add tabs for Solve, Investigation, Learning, Cooperation and Archive. Default to the active book and next decision. Show mode, cohort, sample size, last contributing attempt and freshness. Hide dormant panels by default. Add short callouts and keyboard-accessible column definitions with numerator, denominator and example. Keep coder and harness colors consistent. Link every gain to its parent, prompt, tests and SIM chain.
- [ ] **Prevent starvation.** While working on the next solve, reserve bounded diagnostic slots for B1/B12 definition conventions, B15 coverage and B22 zero-key alignment. Advance one verified hypothesis per slot. Return to the active book after the slot.

## P2 · Test RL and multi-agent learning cheaply

- [ ] **Alternative Terminal-Bench experiments.** Use Terminal-Bench 2.1 for training and reserve Terminal-Bench 4 for held-out evaluation. Verify versions, licensing and task overlap before running. Freeze the learned policy, SIM memory and budgets before evaluation. Compare task success, tokens, execution time and model switching costs against a fixed harness.

- [ ] **Maintain a benchmark ladder.** Start with the synthetic DDPP masks. Add executable parser microtasks for alternating classes, interrupted runs, homonyms, cross-page definitions, extra indexes and API errors. Tune difficulty on development seeds for frequent wins. Freeze separate evaluation seeds and unseen layouts. Compare matched budgets, time to first solve, regressions and cost. Promote only promising arms to a small real-book trial.
- [ ] **Compare policies.** Start with an interpretable contextual bandit and pooled Beta estimates. Compare to the fixed nearest-solve rule. Test richer crossed model, strategy, layout and stage effects only once data support them. Keep the hurdle policy in shadow until it improves decisions on held-out tasks.
- [ ] **Evaluate delayed credit.** Define an episode from diagnosis to promotion or abandonment. Compare short eligibility traces with TD or factored Dyna-Q+ when actions change later options. Validate learned transitions on held-out episodes. Use historical logs for debugging and prediction. Doubly robust policy evaluation requires defensible action probabilities and overlap. Do not invent propensities for old deterministic choices.
- [ ] **Test MARL explicitly.** Compare one model acting alone, one model playing several roles, and separately assigned planner, coder and reviewer under equal total token and time budgets. Include a no-SIM control. Track team solves and marginal contribution using randomized role or message ablation. Learn role assignment only after demonstrating a cooperation benefit. Do not pay agents merely for sending messages.
- [ ] **Verify transfer.** Freeze a successful parser and hypothesis, then replay on other layouts. Track unchanged success, cost to adapt and regressions. Separate transfer from retrieval on the training book.

## P3 · Portability and authoring

- [ ] Version the common SIM envelope and adapter interface for Ollama, Codex CLI, VS Code and DeepSeek. Test quota-aware handoff, context limits and resume without losing lineage.
- [ ] Build the authoring card UI with reorder, grouped alternatives, preferred choice, zoom, zen mode, steering events and version history. Trial on a small narrative before a larger Diogones or comics project.
- [ ] I recall that the sim paper used only 10 sim messages per task and I think the gave them fairly basic coding tasks from a data set. Our approch faces scaling problems I did not expect but also exceed the original in many ways. We should consider such problems for testing RL and MARL quickly.




## Data science ideas

- use Permutation Feature Importance (PFI) via the TreeSweeper pacage to identify influential features in model predictions and guide feature selection or debugging in linear function approximators and fishbone diagrams models.
- explore SHAP (SHapley Additive exPlanations) values for more granular attribution of feature contributions, especially in complex or ensemble models.
- are the branches of a fishbone diagram independent or do they have a hidden interaction?

## Completed

- Runtime plugin foundation, centralized role construction, deterministic tool
  plugins, named BAML contracts, role policies, repair safety, policy boundary,
  orchestration boundary, observability, and fast handoff routing.
- Evaluator/P0 protections: distinct metrics, persistent focus, local edits,
  test gates, repeated-failure handling, and decision-path traces.
- Durable harness-feedback inbox with deduplication and repeated-request
  priority promotion.
- Typed harness repair actions: update an existing plugin, add a new plugin
  module, update runtime YAML, update BAML contracts, or make a supporting
  harness edit; all actions still become deterministic, reversible patches.
- Duplicate-AST circuit breaker with bounded recent-action history, pivot
  instruction, and branch-local repeat cap.
- Historical strategy experiments: mutation sensitivity, constrained/boundary
  DDPP, spin-glass/fuzz controls, function-level generation, and Bayesian
  mutation selection. These remain evidence, not default production policy.

The archived checklists above are intentionally retained. Items marked with
strike-through are obsolete duplicates, not deleted history.
    

