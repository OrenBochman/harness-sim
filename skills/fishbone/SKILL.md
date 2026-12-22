---
name: fishbone-distribution
description: Represent, update, search, expand, transfer and compose Bayesian fishbone distributions for lifelong experimental hypothesis testing. Use when managing competing hypotheses, SIM discoveries, probe results, experimental uncertainty or agent exploration.
---

# Fishbone Distribution

## Purpose
Maintain a compact, open-ended hypothesis graph that humans, language models and deterministic agents can read and manipulate. Separate hypothesis credibility, experimental efficacy and search allocation. Keep the experimental harness external.

## Canonical text notation

```text
@fishbone epub-01 | Extraction failure
  a01 | 0:0 | Incorrect selector
    c01 | 5:1 | Incorrect tag
    c02 | 3:1 | Incorrect class
    * | 0:0
  b02 | 2:8 | Incorrect segmentation
  ~~b03 | 0:60 | Encoding problem~~
  * | 0:0
```

Use two ASCII spaces per level; split lines with `splitlines()`, remove indentation and optional surrounding `~~`, then split with `split('|', 2)`. A stack reconstructs parent relationships. Hashes identify canonical hypotheses; example IDs above are illustrative. Use stable content hashes of canonical hypothesis descriptions including semantic scope; deduplicate equivalent descriptions separately. `s:f` records local binary observations, not inherited pseudo-counts. `*` is a parent-scoped generator. Strikeout means inactive, not deleted. Distinguish exhausted, rejected and administratively retired in metadata. Internal counters are direct observations only; derive aggregates separately. Never count an observation twice.

## Python representation

Use a normalized dictionary with immutable records and pure transformations. Keep compact text as the context projection.

```python
from typing import NamedTuple

class H(NamedTuple):
    text: str
    s: int = 0
    f: int = 0
    active: bool = True

F = {
    'root': 'root',
    'nodes': {'root': H('Extraction failure'), 'a01': H('Incorrect selector')},
    'edges': {'root': ('a01',)},
    'generators': {'root': {'alpha': 1.0, 'queue': ()}},
    'meta': {},
}

mean = lambda h: (1 + h.s) / (2 + h.s + h.f)
update = lambda h, y: h._replace(s=h.s+int(y), f=h.f+int(not y))
normalize = lambda d: {k:v/sum(d.values()) for k,v in d.items()}
```

Require positive total for normalization; validate binary outcomes. Generators are stored separately and rendered as `*`. Scope evidence to experiment, intervention, context and hypothesis. For shared DAG nodes, keep edge/context-specific evidence when observations are not exchangeable. Prevent cycles. Optional metadata stores prior parameters, evidence references, retirement reasons, proposal provenance and population state. The text view is intentionally lossy unless accompanied by metadata.

## Bayesian semantics

- Efficacy: Beta(a+s,b+f), default a=b=1. Use posterior means, credible intervals, Thompson sampling and practical threshold tests.
- Credibility: mutually exclusive sibling hypotheses have a categorical distribution. Initialize known alternatives symmetrically with a reserve for unknown alternatives. Update by likelihood ratios for actual observations under each alternative. Beta success rates alone do not identify causal credibility.
- Dirichlet conjugacy applies to observed categorical assignments, not arbitrary binary test outcomes. For a Dirichlet process (DP) partition with concentration alpha and assignment counts n_i, predictive weights are n_i/(N+alpha) and alpha/(N+alpha) for a new cluster. Existing unobserved hypotheses may receive explicit base-measure mass. A finite named partition plus reserve is a DP-inspired approximation unless a base measure and assignment model are specified.
- Leaf credibility is the product of conditional probabilities along a tree path; branch mass is the sum of disjoint descendant masses. For DAGs, use a defined joint factorization rather than summing overlapping paths.
- Keep search probabilities separate from posterior credibility. Mask unavailable actions and renormalize the policy only.

## Generator lifecycle

1. Bottom-up: ingest new hypotheses from SIM reports into a parent-scoped proposal queue. Do not admit immediately.
2. When `*` is selected, deduplicate queued proposals and admit a valid candidate. Preserve provenance.
3. Top-down: only when the queue is empty and local progress stagnates, request a planner proposal, deduplicate, and admit if valid.
4. If the queue is empty and progress is adequate, mask `*` without changing posterior reserve mass.
5. Initialize new hypotheses with the declared prior and update the partition consistently. Do not fabricate observations.
6. Evaluate generator utility by downstream useful evidence or reward per cost, not novelty alone.

Stagnation is configurable: rolling reward improvement, information gain per cost, or exhaustion of available probes. Keep bottom-up admission available even without stagnation. Use deterministic queue handling by default; policy may learn prioritization.

## Eviction

Optionally use a Moran-style finite active population with fitness-based replacement, distinct from DP admission. Retire exhausted arms (no remaining meaningful variants), statistically rejected arms or arms excluded by policy. Preserve counters and history; render strikeout. Permit explicit reactivation when context or evidence changes. Do not treat retirement as proof of falsehood or silently remove posterior mass. A true Moran process requires an explicit population and replacement kernel; deterministic retirement is also valid.

## Functional interface

Implement pure functions returning new states or query results:

- `parse(text)`, `render(F)`, `mermaid(F)`, `validate(F)`
- `leaves(F, branch)`, `aggregate(F, branch)`, `posterior(F, h)`
- `credibility(F, branch, likelihood)`, `search(F, policy, context)`
- `observe(F, h, outcome, evidence_id)`, `propose(F, parent, candidate)`
- `admit(F, parent)`, `retire(F, h, reason)`, `reactivate(F, h)`
- `bifurcate(F, branch, threshold)`, `summarize(F, branch)`
- `transfer(F, weight)`, `pool(Fs, weights)`, `merge(A, B)`
- `product(A, B)`, `condition(A, B, factors)`, `marginal(J, variable)`
- `experiment_query(F, h, graph)`

Search may use Thompson sampling, Upper Confidence Bound, information gain or expected improvement per cost. Expose actions test, descend, ascend, switch fishbone, generate, retire and reactivate. Bifurcate when calibrated posterior mass warrants focusing on a branch; retain the unknown reserve and allow reversal. Efficacy threshold tests are not tests of mutually exclusive causal hypotheses.

## Transfer and composition

- Transfer: use discounted evidence as a power prior, Beta(a+w*s,b+w*f), retaining new local counters separately. Learn transfer weights from available evidence, e.g. probe response profiles, shared functional skeleton or publisher; do not assume direct access to documents.
- Pool: weighted evidence from multiple contexts, Beta(a+sum(w_i*s_i),b+sum(w_i*f_i)), with provenance and deduplication. Include unsuccessful experiments. Consider hierarchical partial pooling when exchangeability is uncertain.
- Merge: combine distinct compatible observations; do not add posterior pseudo-counts repeatedly.
- Product: independent categorical spaces compose lazily as P(A,B)=P(A)P(B).
- Condition: dependent spaces require P(B|A) or a joint factor model with additional interaction evidence. Do not infer dependence from marginal counters alone.
- Marginalize joint distributions to recover individual fishbones. Preserve provenance and context throughout.

## Harness contract

Accept SIM reports and probe outcomes, including batches from deterministic probe generators between language-model calls. Record hypothesis ID, experiment ID, context, intervention, result and cost; keep rich metrics in the experiment graph. Return compact summaries, candidate actions and uncertainty. Support navigation between fishbones, branches and leaves. Do not execute experiments merely because a hypothesis is present. Keep probe implementations and planner calls external.

Use hashes to query the experiment graph. Fishbone topology expresses hypothesis decomposition, not causal identification. Counterfactual queries require explicit causal assumptions, interventions and an appropriate structural causal model or identification strategy.

## Validation checklist

- Text round-trip preserves topology, IDs, counters and active status.
- Duplicate evidence cannot increment counters twice.
- Posterior and policy distributions normalize independently.
- Generator reserve is preserved when the action is masked.
- Queue-first admission; planner calls only under stagnation with empty queue.
- Retired hypotheses remain inspectable and can be reinstated.
- Transfer does not contaminate local observations or duplicate inherited evidence.
- Independent products marginalize correctly; dependent compositions require factors.
- Report missing likelihoods, unsupported causal claims and assumptions explicitly.

## References

Ferguson (1973), A Bayesian Analysis of Some Nonparametric Problems.
Teh et al. (2006), Hierarchical Dirichlet Processes.
Ibrahim and Chen (2000), Power Prior Distributions for Regression Models.
Koller and Friedman (2009), Probabilistic Graphical Models: Principles and Techniques.
