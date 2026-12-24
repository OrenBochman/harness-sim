# Harness improvement sprint

## Goal

Improve the harness in response to recurring SIM problems without stopping a successful run. A generated plugin is complete only when it is loaded, called by a real solver path, and measurably changes the behavior named in its request.

## TODOs

- [ ] Capture the issue/use case, root-cause hypothesis, activation point, expected behavior, and predicted cases before editing.
- [ ] Version every agent prompt by role and content hash, with a readable revision history and provenance.
- [ ] Support prompt-only changes as first-class harness interventions: propose, review, replay, activate at a safe turn boundary, measure, and roll back by restoring the prior prompt version.
- [ ] Compare prompt-only outcomes against the linked SIM issue and record model/runtime, prompt version, sample counts, fixed/missed cases, and disposition in the same learning history used by code interventions.
- [ ] Allow an intervention to add a plugin and wire its consumer, or schedule a linked follow-up integration intervention when the first change only adds the plugin.
- [ ] Review the exact diff and run syntax, scope, regression, and original-agent replay checks before promotion.
- [ ] Hot-load compatible plugin and solver changes transactionally. Keep the old implementation active until the new one loads and passes a smoke check. A successful hot-load must continue the same run.
- [ ] On load or replay failure, restore the previous active implementation, record the failure, and keep the run alive for a follow-up or rollback decision.
- [ ] Record per-problem intervention history: rationale, patch and call site, predictions, replay cases, fixed/missed outcomes, sample counts, regressions, model/runtime provenance, and disposition.
- [ ] Feed relevant prior attempts and measured outcomes to the harness fixer so it can continue, revise, replace, integrate, or recommend rollback based on evidence.
- [ ] Add synthetic tests for plugin activation, hot replacement, failed replacement rollback, linked integration follow-up, replay outcomes, and run continuity.

## Sprint order

### 1. Prompt versioning and soft interventions

Give each agent role a stable prompt identity and immutable content hash. Store
revisions with their rationale, linked issue, model/runtime provenance, and
created/activated timestamps. Allow a prompt-only proposal to pass the same
review and original-request replay gate as code, then activate it at a turn
boundary and keep the prior version available for rollback. Measure issue
recurrence and replay cases against the active prompt version so the harness
can tell whether wording changes solved the failure before escalating to code.

**Accept when:** a prompt revision can be traced to an issue, replayed,
activated without restarting the run, compared with its predecessor, and
rolled back while retaining both versions and their outcome records.

### 2. Issue and intervention contract

Add required proposal fields for use case, root cause, activation point, expected effect, and predicted replay cases. Persist them with request and patch IDs. A bare implementation file without a consumer is an incomplete intervention.

**Accept when:** logs identify what failure the change addresses, where the component runs, and how the original failure will be replayed.

### 3. Review and replay gate

Run candidate changes in an isolated copy. Review the exact patch, check scope and syntax, run the focused suite, and replay the original requesting agent with deterministic synthetic fixtures. Record per-case pass/fail and broader regression measurements. Do not promote a candidate that has not been called by the replayed path.

**Accept when:** the replay demonstrates the predicted behavior at the real call site, and unrelated protected cases show no regression beyond the configured tolerance.

### 4. Live plugin composition

Introduce a stable loader/dispatcher for configured harness plugins and a transactional hot-swap lifecycle. Reconcile the active composition after promotion; preserve the current plugin until the replacement is ready. If a new plugin needs a second integration intervention, queue it with the original request and continue running.

**Accept when:** a passing change becomes active in the current process and the next normal agent turn uses it, with no checkpoint-and-stop success path.

### 5. SIM-style outcomes and decisions

Maintain append-only problem records with ordered attempts. Each attempt stores proposed and observed outcomes, provenance, cost, review/replay results, and fixed/missed cases. Use enough observations before marking resolved; classify unresolved cases for follow-up and regressions for rollback review. Retain prior attempts after replacement or rollback.

**Accept when:** the next fixer prompt includes relevant prior attempts and measurements and can distinguish resolved, still failing, not yet measured, and regressed issues.

### 6. Recovery and restart boundary

Exercise failed import, failed health check, failed replay, rollback, and incompatible core edits. Keep the previous live implementation available on every failed activation. Reserve restart-required status for changes that cannot safely hot-load; never stop the run on a successful hot-load.

**Accept when:** failure paths preserve a working harness and their ledger state survives resume; the sprint is safe to restart only after the relevant tests pass and no live candidate is half-applied.

## Current implementation checkpoint

The proposal contract, linked plugin-integration follow-up, transactional context
hot swap, live solver class rebinding, rollback-on-load-failure, issue history
in fixer prompts, and synthetic continuity tests are implemented. Targeted
validation currently passes.

The sprint is not complete: the promotion gate does not yet replay the original
requesting agent through its real task path and record case-level fixed/missed
results before activation. Health-check and replay-failure rollback also need
explicit coverage. Keep those as the next sprint items; do not represent the
current synthetic tests as an original-task replay.

## Research basis

- SIM groups recurring failures by issue, keeps ordered attempts with rationale
  and outcomes, and lets later attempts revise or replace earlier changes: [paper](https://arxiv.org/html/2611.18856v2).
- CORDIS documents live plugin composition and hot module replacement with
  lifecycle cleanup: [HMR tutorial](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-tutorial/06-composition-and-hmr.md).
- CORDIS replay support uses fixed transcripts against the agent: [LLM replay docs](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/test-support/llm-replay/README.md).
