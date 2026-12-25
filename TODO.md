# Project backlog

This is the single source of active TODOs. Detailed harness sequencing lives in
[HARNESS_IMPROVEMENT_SPRINT.md](HARNESS_IMPROVEMENT_SPRINT.md). Project evidence
and the book queue live in [STUDY_AUDIT.md](STUDY_AUDIT.md). Synthetic-only
fixtures must be used for development; do not inspect or process private
`data/` contents.

## P0 — reliable progress and project cleanup

### Solve and verify

- [ ] Solve a seventh book with an auditable explanation. Start with B5, then B23;
  keep bounded diagnostic slots for B1/B12, B15, and B22. The four real B5
  cases still need confirmation. Use `experiment meta --resume --model all` to
  resume across the available model roster when appropriate.
- [ ] Compare duplicate-AST rates with context-saturation flags across runs
  before changing sampling parameters. Do not tune repeat penalty,
  `repeat_last_n`, temperature, or `min_p` without this evidence.

### Code execution sandboxing

- [ ] Inventory every path that executes model-generated or candidate code,
  including parser workers, harness patch tests, agent shell tools, and entry
  point wrappers. Record which boundary each path currently uses.
- [ ] Route untrusted code through one sandbox runner with an explicit policy.
  Use Bubblewrap where available or a separately evaluated container backend;
  isolate filesystem and process namespaces, remove network access, expose only
  required read-only inputs, provide a bounded temporary write area, and set
  CPU, memory, file-size, and time limits.
- [ ] Make sandbox setup fail closed. Do not silently fall back to host
  execution when Bubblewrap or the configured backend is unavailable. Keep
  trusted administrative commands separate from generated-code execution.
- [ ] Replace or constrain direct shell execution in `BashToolPlugin` and run
  `HarnessPatchAgent` candidate test commands inside the same policy boundary.
  Preserve needed test fixtures through explicit synthetic inputs.
- [ ] Add synthetic tests for blocked filesystem and network access, resource
  limits, timeout handling, and unavailable-backend behavior. Verify that
  allowed test outputs still return correctly and that no private data is
  exposed to the worker.

### Repository and documentation cleanup

- [ ] Remove obsolete or redundant files and directories after verifying that
  migrated code and documentation have no active references.
- [ ] Move documentation into a clear directory structure. Start with an
  overview page linking the docs, then add consistent front matter where it
  helps tools find ownership, purpose, and status.
- [ ] Maintain a practical playbook of use cases and tool sequences. Reflect
  the current project layout and make the relevant guidance accessible to the
  supported top-level agent environments.
- [ ] Add an agent-facing execution entry point and project map showing
  component responsibilities, entry points, and relationships. Reduce context
  loading by supporting conditional source/document loading from concise
  metadata headers where that proves useful.
- [ ] Document unbounded logs and data streams, how their size is measured, and
  how to access them through bounded summaries or search. Define sufficient
  statistics for policy learning; do not inventory private lexicon contents.
  When paid agents need access, provide a token-bounded local-model summary and
  up to three source samples on request rather than dumping the stream.

## P1 — make harness learning change a decision

- [ ] Complete the harness intervention lifecycle: replay the original request
  through its real call site, record per-case outcomes, and choose continue,
  follow-up, or rollback from measured evidence. Cover health-check and replay
  failure recovery. Incompatible code edits now checkpoint and replace the
  interpreter with a `--resume` handoff. See the
  [harness improvement sprint](HARNESS_IMPROVEMENT_SPRINT.md).
- [ ] Complete prompt-only intervention evaluation: replay the original
  requester, join fixed/missed cases and later issue recurrence to the prompt
  version, and use those outcomes for follow-up or rollback. Role-scoped prompt
  modifiers, content hashes, per-call logging, next-call activation, and
  reversible patch history are now implemented.
- [ ] Make intervention measurements decision-ready: connect request, proposal,
  prompt or patch, call site, replay, samples, cost, fixed/missed cases,
  regressions, and disposition. Show unread and outstanding requests and later
  gains in the dashboard.
- [ ] Make the dashboard easier to use for the next decision. Organize Solve,
  Investigation, Learning, Cooperation, and Archive views; show freshness,
  sample size, and numerator/denominator; link gains to their evidence and
  intervention lineage.
- [ ] Improve and calibrate value-function features and targets on held-out
  synthetic faults. Separate pre-generation features from draft-ranking
  features; predict validity, gain, regression risk, and cost separately.
- [ ] Use isolated mutation evidence to test whether diagnostic signals find
  the correct edit site on hidden seeded faults. Keep diagnostic utility,
  accepted gain, and cost as separate outcomes.
- [ ] Join SIM authoring, retrieval, actual prompt inclusion, adopted change,
  replay, and later gain. Reconnect delayed card credit in focus and use matched
  synthetic withholding trials; keep safety guidance unconditional.
- [ ] Add steering that captures user intent, routes the relevant request and
  bounded context to the right agent, and reports recommendation status and
  blockers. Make each capability's state and recent outcomes inspectable in the
  dashboard.
- [ ] Reserve bounded diagnostic slots for B1/B12 conventions, B15 coverage,
  and B22 zero-key alignment while continuing the active solve.

## P2 — test learning and multi-agent ideas cheaply

- [ ] Implement the hierarchical Bayesian bandit connecting fishbones to the
  mutation selector. Show counts in Mermaid charts and probabilities in the
  dashboard; validate on matched synthetic fixtures before using it live.
- [ ] Run a Bayesian design trial against cheapest-first and random probes on
  matched fixtures. Log priors, predictions, observations, posterior changes,
  decisions, and time cost.
- [ ] Build a benchmark ladder from synthetic DDPP masks to parser microtasks
  and unseen layouts. Compare nearest-solve, contextual bandit, pooled Beta,
  and hurdle policies with matched budgets; report solve rate, regressions,
  time, and cost.
- [ ] Explore a contextual bandit for agent context selection (Betty-Boop):
  model task similarity, available resources, remaining context, completion
  probability, and token cost. Review relevant prior art before choosing the
  method; test on held-out tasks.
- [ ] Evaluate delayed credit and cooperation with no-SIM, one-agent, and
  planner/coder/reviewer variants under equal budgets. Test transfer on unseen
  layouts and report adaptation cost separately from retrieval.
- [ ] Integrate an RL-Glue-like interface as a reusable skeleton for agents and
  harness components. Define hooks first; only add a dependency if the chosen
  integration requires it.
- [ ] Study the scale limits of SIM-style feedback on synthetic tasks, including
  message budgets and task difficulty, before extending RL or MARL experiments.

## P3 — portability and authoring

- [ ] Train on Terminal-Bench 2.1 and reserve Terminal-Bench 4 for held-out
  evaluation. Verify versions, licensing, and task overlap; freeze policy,
  memory, and budgets before evaluation.
- [ ] Version the common SIM envelope and adapters for Ollama, Codex CLI, VS
  Code, and DeepSeek. Test quota-aware handoff, context limits, and resume
  without losing lineage.
- [ ] Explore PettingZoo AECEnv and Docker for reusable parser environments,
  after defining a synthetic environment boundary and setup-cost baseline.
- [ ] Build the authoring card UI with reorder, grouped alternatives, preferred
  choice, zoom, zen mode, steering, and version history. Trial on a small
  synthetic narrative first.
- [ ] Explore permutation feature importance and SHAP for feature attribution;
  test whether fishbone branches are independent or interact before using
  these explanations to guide policy changes.

## P4 - Ideas to explore

- [ ] Split the dashboard into tabs for different types of metrics and controls, improving navigation and usability.
- [ ] Add dashboard tabs to list harness improvement attempts and their outcomes, including successful and failed attempts.
- [ ] shrinkwrap files for token economy.
- [ ] migrate the experiment to a graph and
- [x] Segment experiment journals into 30-row active JSONL tails and batched Parquet parts; add legacy migration and scored-only run queries.
- [ ] Add summary-backed retention and pruning for old Parquet parts while preserving unresolved intervention lineage and useful score aggregates.
- [ ] create an except of the current experiment -- basically all that scored steps that made progress, their sim messages and journal enteries.

## Current status

The runtime migration and the core synthetic P0 protections are implemented.
The evaluator and known-fix recovery have synthetic coverage; the remaining
real-book confirmation is called out above. The harness sprint has proposal
contracts, linked integration follow-ups, hot-swap/rollback foundations, and
synthetic continuity checks, but it does not yet replay the original requester
through the real task path.
