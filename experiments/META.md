# Continuous harness study

From the repository root, start a local study with the existing Python
environment, Bubblewrap, Ollama and saved Parquet references.

```sh
./experiment meta --open
```

The dashboard URL is printed in the terminal. Keep that terminal open.
Ctrl-C pauses the run. Resume using the same model group and pinned sources.

```sh
./experiment meta --resume --open
```

For an unattended Linux run that survives closing the terminal, start this
instead of the foreground command. Keep the machine awake and drive connected.

```sh
mkdir -p experiments/runs
nohup ./experiment meta > experiments/runs/meta-launcher.log 2>&1 </dev/null &
tail -F experiments/runs/meta-launcher.log
```

From a second terminal, follow the detailed events or request a stop after
the current generation. The next resume removes the STOP marker.

```sh
tail -F experiments/runs/meta-latest/run.log
tail -F experiments/runs/meta-latest/sim.jsonl
touch experiments/runs/meta-latest/STOP
```

For a finite trial on selected books, use the following. The attempt limit
is the total number of new generations across the entire study. An odd
limit can pause between the two halves of a matched comparison.

```sh
./experiment meta --books 14,15 --model four --block-seconds 120 --attempts 24 --open
```

## What learns

- With no flags, all five local models share a queue of numbered EPUBs with
  saved references. Missing exports are excluded. The study prefers the
  least attempted unsolved book. Once every book has a solution it keeps
  measuring harness variants. The target is team coverage, with one winner
  per book. Cross-book reuse is tested by replaying earlier candidates.
- The scheduler uses UCB1 over blocks. Every model gets an initial block.
  After a pair finishes it checks a soft 90-second budget and a hard cap
  of 12 attempts per block. Faster models can make more attempts. Credit
  is 50% positive gain over the book's previous best, 40% adjusted reward
  and 10% runnable novelty. Block value is summed credit per elapsed second
  times 15, capped at 1. Loading counts toward the block. Each model keeps
  its own failure history and output budget.
- A second UCB1 chooses retrieval by mean pair credit. It compares highest
  score, random sampling weighted by squared score, BM25 lexical relevance
  with a quality weight, model requests, and no retrieval. The index keeps
  up to 16 distinct high-scoring programs per anonymous layout from
  completed or paused runs and current attempts. It retrieves at most one
  compact candidate. Historical scores can come from different experiments.
  Only fresh exact matches count for coverage.
- The model may request the next agent-directed lookup on that book using
  `# sim: best`, `# sim: weighted` or `# sim: bm25 links paragraphs`.
  It can select a regression suite with `# checks: missing extra order_ok`.
  The allowed checks also include duplicates, whitespace_only, wrong_text,
  first_ok and last_ok. These are local assertions over the saved reference.
  No model-authored test code runs against the reference.
- For a retrieved candidate, two calls use the same book, model, candidate,
  seed, temperature and output budget. Only one gets the additional test
  report. Their order is randomized. The dashboard reports the mean paired
  difference in the original accuracy score, with tests minus without.
  With no candidate, two different seeds are used and excluded from this
  statistic. These are in-sample measurements. Adaptive allocation and
  repeated books limit causal or generalization claims.
- Each new study imports older candidate memories and starts fresh bandits.
  Resume reconstructs statistics and the current pair from the log. A
  generation interrupted before scoring may repeat. Models never change
  the evaluator, production parser, Parquet or their own weights.

## Inspect results

The private directory `experiments/runs/meta-latest/` points to the latest
study. The monitor shows the last 500 attempts and whole-study coverage.
Open progress.json for per-model time, pulls, per-book winners, skipped books
and retrieval statistics. Scores, SIM events, prompts and code are saved
per attempt. A replay winner is saved in replay-N.txt and a new winner in
winner-N.txt, where N is the book number. These are untrusted programs.
Never run them outside the isolated worker.

The harness checks saved source and reference fingerprints when loading a
book. Avoid moving books or re-ingesting during a study. It skips unreadable
books, stops if none are usable, pauses below 1 GiB free disk space and
limits retries on persistent Ollama failures. Logs grow for the life of the
study. Run only one meta process at a time. Server access is loopback only.

## Useful novelty and historical scores

The bandits use `useful-novelty-v2`. For adjusted task reward R, positive
gain G over the best score before the pair, and novel runnable candidate
indicator N, the scheduling credit is

```
0.5 G + 0.4 R + 0.1 N sqrt(R)
```

Both siblings have the same baseline. Zero task reward earns no credit.
UCB exploration continues. On resume the harness reconstructs earlier
credits under this rule for the model and retrieval bandits, including
an unfinished block. It keeps old scores.jsonl entries unchanged. New rows
record credit_version, pair_baseline and novelty_credit. progress.json
reports the credit version and number of records recalculated.

## Optional SIM portfolio

Start a **new** study after stopping the current one to add a sixth
retrieval arm. Resume preserves the arms the study started with.

```sh
./experiment meta --portfolio --open
```

The portfolio arm keeps single-letter HTML tags during BM25 search and
ranks programs by lexical relevance, source reward, layout match and the
observed fraction of positive replays for that candidate and target layout.
It uses a Beta(1,1) prior with one observation per completed retrieved pair.
This estimates positive replay probability, not full solution probability.

It samples among three pools. A greedy determinantal point process (DPP)
approximation chooses up to six diverse programs from the best 32 matches
using normalized square-root term counts. This core receives 60% of the
draw weight, the newest four indexed matches in the shortlist receive 20%,
and the remaining relevant non-core matches receive 20% when available.
The recent pool can overlap the other pools. The tail covers only indexed
candidates, subject to the existing per-layout cap. Scores include the
selected lane and parent key. The model sees just one candidate. The
portfolio changes retrieval only, without token-level decoding controls.

## Switch to function edits

Run this in a new terminal from the project root to pause an active
meta study after its current attempt, wait for its lock and resume the
same checkpoint. If already paused, it resumes immediately.

```sh
./experiment meta --resume --handoff --functions --open
```

When following an already-open dashboard, use `--no-web` on the handoff to
avoid starting a duplicate monitor:

```sh
./experiment meta --resume --handoff --handoff-model qwen2.5-coder:1.5b --no-web
```

For model routing, discounted Thompson sampling uses a 30-use half-life by
default. Short studies can forget faster; long meta studies can retain more
history:

```bash
./experiment meta --resume --thompson-half-life 10 --no-web
```

The setting is stored in `run.json` and the bounded hopper checkpoint, so a
resume keeps the same discount unless explicitly changed.

Keep the terminal open or launch in the background with nohup. Use the
printed URL even if another monitor is running. A pending comparison
finishes under the old mode. Function mode starts with the next new pair
and persists on later resumes. Ctrl-C pauses. Subsequent restarts need
only `./experiment meta --resume --open`.

A fixed driver groups blocks by nonempty headword within each page.
Models replace exactly one of blocks(page), headword(block),
definition(group, word) and normalize(text). Existing monolithic programs
remain SIM examples. They are not automatically rewritten. Each book
starts from a common scaffold and retains its best fully evaluated
positive-scoring modular candidate. Both siblings see the same base.
The prior targets missing headwords or block boundaries first, definition
errors when at least 80% of sampled keys match, and normalization for
whitespace errors. Every fifth pair revisits another helper.

Generation is capped at 320 tokens. The harness rejects malformed edits
before running generated code. An isolated worker probes return types or
normalization on synthetic inputs, then evaluates sampled entry pages
(first, middle, last and one negative page if possible). Loss of exact
matches, first or last matches, or key coverage without an exact gain can
reject the edit early. These checks are heuristics and can discard useful
tradeoffs. Only a full evaluation can win. A page-local driver cannot
handle every possible cross-page layout.

Inspect N.edit.txt for the proposed function, N.parts.json for components
that passed preflight, and N.code.txt for the evaluated candidate or
rejected source. Scores include helper, base_id, sample_checks and
fast_fail. The dashboard counts early rejections and full evaluations.
Compare output tokens and wall time before claiming a speedup.

## Adaptive function search

From the project root, opt into online learning on the existing checkpoint.

```sh
./experiment meta --resume --learn --restart-ollama --embed-model embeddinggemma-2:latest --open
```

Keep the terminal open. Use Ctrl-C to pause and `./experiment meta --resume --open`
to continue. The three options persist in this study's local run.json. Omit
`--restart-ollama` on first use to leave service management to the operator.
Omit `--embed-model` to use sparse text vectors alone. The study finishes any
pending comparison pair before switching to sequential edits. Compare the new
phase separately by filtering scores.jsonl for `learning: true`.

```sh
tail -F experiments/runs/meta-latest/run.log
code experiments/runs/meta-latest/hypotheses.md
```

Each book starts from its best evaluated modular parser or the tested scaffold.
The two new helpers accept pages and entries by default. The entry filter sees
previously accepted (word, definition) pairs so separate senses can survive.
A solved parser gets a full evaluation on another unsolved book when that book
is scheduled. Only a complete pass counts. See transfers.jsonl for results.

The prompt reports exact matches, missing and extra rows, duplicates, definition
errors, order, a structural probe and at most one short SIM card. The scheduler
rotates between low scores, near solves and books waiting longest. A primary
symptom supplies the initial helper choices. Beta sampling tracks improvements
per helper, prompt strategy, hypothesis and model. The Mermaid ledger counts
non-improvements once each and estimates the chance of improving with a given
edit using (wins + 1) / (tries + 2). These observations cannot establish causation.

Temperature starts at 0.35, rises by 0.10 per stalled visit up to 1.05 and
resets on improvement. Redraws can reach 1.10. After creative prompts and
random helper exploration, diversity rounds draw up to three alternatives.
A greedy DPP selects one helper conditioned on the incumbent, using syntax
features and a learned linear value estimate. Selection operates on complete
functions. Each draw costs tokens. Only unseen assembled ASTs for that book
advance to contract checks, sample regression tests and full evaluation.

Quality weights headword precision and recall at 15% each, definition F1 at
30% and exact F1 at 35%. An ordered full pass scores 1. The original reward
remains available. Learning credit is positive quality gained over the best
modular solution times (1 - runtime penalty). Solved books have a ceiling of 1.
The AST predictor learns signed changes. A second linear predictor shares
delayed credit among up to three recent SIM retrievals for the same book.

Inspect progress.json under learning for incumbents, check counts, untested
helpers and transfer results. Fast rejection credit sums 1 / (1 + evaluation
seconds) by first failing stage. Check N.draws.json for rejected generations.
Reviews after gains and every fourth stall go to reviews.jsonl. They can propose
a diagnostic probe, helper, regression check or hypothesis branch. Reviews
are suggestions only. Dense embeddings are cached locally in card-vectors.jsonl
in batches of up to 32 at block boundaries. Sparse retrieval continues if the
embedding service fails.

Recovery tries a noninteractive user or system restart of ollama.service on a
second consecutive connection or server failure. It requires existing systemd
permissions, can interrupt other Ollama clients, and has a ten-minute cooldown
within a process. Four consecutive retryable failures pause the study.

## Reading the adaptive dashboard

Refresh the monitor tab to load HTML changes. To load a newer dashboard
backend alongside an existing study, use a separate terminal in the repository.

```sh
./experiment watch --port 8766 --open
```

This read-only viewer follows the existing scores. Closing the viewer with
Ctrl-C leaves the study running. Use the URL printed by the viewer if the
requested port was already in use.

- **Rankings** compare models and mutation strategies over all adaptive
  attempts or the most recent 20, 50, 100 or 500. The older summary and
  individual attempt table retain their 500-submission limit. Gain measures
  raw improvement over the incumbent. The SIM column attributes delayed
  learning targets to retrieved cards. Strategy assignment depends on prior
  failures, so the rankings are observational.
- **Book heatmap** uses the current incumbent for each book across all
  attempts. Click a book to see its outgoing reviews. An exact match count
  can include every reference row even when surplus rows prevent a pass.
- **Fishbone** groups unsuccessful edits by the primary symptom. Expand
  Mermaid source for the chart from hypotheses.md and helper outcomes for
  the smoothed improvement probabilities.
- **Outgoing SIM reviews** show the review fields recorded in scores.jsonl
  after gains and every fourth stall. Select an attempt to inspect its incoming
  memory. A review without a parsed request is marked explicitly. The feed
  is independent of the ranking window.

## SIM lineage and the request ledger

In the adaptive monitor, select **SIM lineage**. Pick a destination and click
a node to see its incoming card, incumbent code parent and outgoing review.
Solid edges follow code. Dashed edges follow the card chosen for the prompt.
The diagram shows up to eight hops. The credit list separately reconstructs
the direct and lagged learning targets. Historical targets can include the
same card repeatedly. A delivery means the prompt included a compact card
(up to 360 characters). It cannot establish that a particular sentence was
visible in full or that a model acted because of it.

The ledger lists each outgoing review, retrievable by book and status.
Short text and common placeholders are marked for clarification by a heuristic.
The next probe may match by default. Branch matches require the same book,
symptom, label and helper. Neither is proof of a new test. New reviews may
request an allowlisted diagnostic. A receipt reports its observed value at
the first later full evaluation on that book. Free text is never executed.
A receipt or later full pass leaves the original free-text request unverified.

### A controlled cooperation trial

At the next planned pause, opt in with

```sh
./experiment meta --resume --collaboration trial --open
```

This setting persists. Use `--collaboration off` on a later resume to disable
it. The study chooses book, helper, strategy and model first. An eligible
offer comes from a different model on this book, targets the selected helper
and has a nontrivial coder request. There is a four-delivery limit per offer.
With no match, ordinary retrieval continues outside the trial.

- **Cooperate** sends the targeted request to the coder.
- **Pass** withholds that request and the ordinary SIM card for this edit.
  The agent still has incumbent code, probes and shared policy history.

Each symptom has separate Beta(1,1) win models for these arms. A win requires
an actual quality increase. Thompson sampling decides 70% of assignments,
with a fair coin for the other 30%. There is no reward for merely acknowledging
a request. Both arms log offer_id and arm. Only a delivered card gets card_id.
Repeated card IDs are removed before updating the three-slot trace in trial
mode. The existing run continues its original policy until deliberately resumed.
The dashboard reports observed wins and gain. These adaptive counts alone
cannot estimate causal effects without accounting for assignment and book mix.

## Token-level diversity lab

Run from the project root. No books or live study checkpoints are opened.

```sh
./experiment ddpp --seeds 25 --budget 12
./experiment ddpp --seeds 25 --budget 12 --model robit/ornith:9b
```

The first command is offline. The second requests one token per unseen prefix
from local Ollama and can compete with an active study for the GPU. Use it
when the GPU is free. Both log results under experiments/runs/ddpp/ in a
separate timestamped directory. distribution.json contains the prior and
request counts. results.jsonl contains one observation per arm, seed and
synthetic book.

This is a constrained decoding prototype. Each program is a six-bit sequence
that turns rejection rules on or off for blank words, empty definitions,
previously seen pairs, index pages, link-only entries and missing headings.
Training checks single faults and a clean example. Held-out checks combine
two or three faults. A solve matches all training cases. Four synthetic books
share overlapping policies. Repeated seeds resample those same four tasks.

The offline prior is hand-written. Ollama mode renormalizes legal bits in the
top 16 token alternatives and caches by prefix across arms. With two legal
bits the full tree has at most 63 nonterminal prefixes. The benchmark never
executes generated Python. It tests short token sequences, not unconstrained
parser generation or a trained deep kernel.

- sample and noisy beam are controls. Walk uses Metropolis moves.
- dpp selects up to three continuations per depth using greedy determinant
  maximization on quality-weighted position and bigram features.
- bucket quantizes log probability before randomized DPP selection.
  diverse-beam penalizes repeated next tokens within the beam.
- nudge discounts a sharpened prior. repel penalizes prefixes shared with
  previous non-improvements. spin adds incumbent attraction. multi-spin
  adds attraction to solutions on preceding books within the same seed.
- fuzz favors flips at positions implicated in failing synthetic edge cases.

Each arm gets the same number of evaluated masks, including repeats. Search
expansion counts can differ. Wall-clock time includes cache misses and should
not be compared directly between arms in Ollama mode.

## Ollama token edits on actual parser helpers

From the project root, hand off the current study after its active attempt
and enable both trials. This also works when the study is already paused.

```sh
./experiment meta --resume --handoff --parser-tokens trial --collaboration trial --open
```

These settings persist. Resume normally with `./experiment meta --resume --open`.
Use `--parser-tokens off` to return to adaptive whole-helper sampling, and
`--collaboration off` to disable the cooperation comparison. The separate
`./experiment ddpp` command still runs the synthetic mask benchmark.

Each model has a reproducibly shuffled block of four assignments. The
experiment selects the book, target helper, model and underlying prompt
strategy as before. The cooperation assignment is separate. For a fair
generation budget, every arm requests one helper draft with the top ten
Ollama log probabilities per position. Reviews and repetition retries can
still add calls.

- **Draft** keeps the sampled helper as a control.
- **Spin** favors local token patterns in the incumbent and penalizes
  similarity to the last twelve unsuccessful edits of this helper on this book.
- **Multi-spin** also favors the same helper from solved books and recent
  improvements on other books. With no available peer it behaves like spin.
- **Fuzz** biases token alternatives toward boundary, Boolean, markup and
  text changes. Beta sampling learns which edit categories helped each
  symptom. It mutates parser code, leaving the reference cases unchanged.

Each alternative changes one Ollama token while retaining the draft suffix.
The probability is conditional on the original prefix. The suffix is neither
resampled nor rescored. At most 96 alternatives are inspected and 24 distinct
eligible helpers enter conditional DPP selection over normalized token pairs
and triples. The selected parser goes through the existing isolated worker,
contract checks, sample regressions and reference scoring. One successful
syntax check does not guarantee the edit is meaningful.

The parser token table under Adaptive leaderboards reports actual substitutions,
missing probabilities and gains split by cooperation assignment. Use the new
dashboard URL printed on resume to see full history. A missing probability
trace or empty candidate pool leaves the sampled draft in place. These attempts
remain in their assigned arms. Inspect `token_trial` in scores.jsonl for the
pool, peer book IDs, substitution and log probability or fallback reason.
The original helper draft and selected edit are in N.draws.json. No full log
probability arrays are saved. Per-model rotation and learned statistics are
rebuilt from completed scores. No prior score is changed by enabling the trial.

### Bounded helper rewind

Opt in at handoff. The existing cooperation setting persists.

```sh
./experiment meta --resume --handoff --rewind 2 --open
```

A positive budget enables the parser token trial. The setting persists until
changed. Use `--rewind 0` to disable retries. The maximum is three extra
generation rounds per attempt, excluding transport and repetition retries.
The draft control is unchanged.

After an ordinary spin, multi-spin or fuzz edit, the harness checks the assembled
parser against the book's AST hashes. It also compares the edited helper body
with the incumbent and up to 12 recent unsuccessful edits for that book and
helper. Near means at least 96% sequence similarity on an AST representation
with at least 45 tokens in each body, or identical body representations.
Similarity is a heuristic. A near edit remains eligible if retries fail.
An exact duplicate never advances to evaluation.

The harness selects distinct branch points from the original Ollama token
alternatives using a greedy DPP conditioned on the draft. Each branch keeps
its prefix through the alternate token and requests a new suffix using raw
completion. This is a fresh request, not a restored inference checkpoint.
The SIM assignment and requested helper stay fixed. A retry varies the seed,
temperature and repair instruction. When no usable branch remains, the harness
requests a new helper. It stops at the first syntactically eligible, sufficiently
different candidate, then runs the normal isolated checks and scoring.

N.draws.json records the original, attempted branches and outcomes. In
scores.jsonl, token_trial records the trigger, rounds, additional reported
tokens and elapsed time. These costs are included in the attempt totals.
The parser token panel separates fresh candidates from measured gains.

## Code value

Open **Code value** in the monitor. A URL such as
`http://127.0.0.1:8768/?value=3450#values` selects a specific learned edit
on that port. With no selection, the panel opens the latest learned pass or,
if none exists, the latest learned edit. Use the helper filter or select a
dot in the error chart to inspect earlier updates.

The quality bars show the five weighted components of the evaluated parser.
The white marks and final column compare against the code parent. Early
rejections have no measured component breakdown. Gain and time-adjusted
credit are separate from the signed learning target.

The read-only monitor replays edit_features and value_target in score order
using the same linear model as the study. Prediction precedes the update,
After update includes that outcome, and Current estimate includes later
outcomes. The helper filter restricts the displayed errors while retaining
the study's shared model. Mean absolute error is compared with predicting
zero on those same edits. Unscored draws and edits lacking features do not
contribute to this comparison.

The code overlay uses the canonical generated helper only when its features
match the recorded vector. Each feature's weight times its normalized value
is divided among its source occurrences. The feature groups and the lines
each sum to the model estimate. This explains prediction arithmetic. There
is no instrumentation of execution frequency or causal line-level reward.

## Mutation-only sensitivity study

Run the following in a separate terminal from the repository root while the
meta study continues. The initial run pins the two saved winners, book and
reference identities, and ordered mutation hashes.

```sh
./experiment mutate --books 10,14
```

Use Ctrl-C to pause, then `./experiment mutate --resume` to continue the latest
mutation study. A new run with `--limit 5` tries up to five edits per book,
rotating across functions. The default is all distinct variants. Follow the
log with `tail -F experiments/runs/mutations/latest/run.log`.

Open **Sensitivity** on the updated monitor. If the current server predates
this feature, use `./experiment watch --port 8769 --open` in a separate terminal.
The viewer shows the latest mutation run for the selected meta study when
the two study IDs match. It refreshes independently of completed meta attempts.

Before scoring a book, the unmodified parser must reproduce its pinned reference
exactly. The runner makes a single AST change to the winner for each variant,
deduplicates by AST hash and executes the entire book in the existing isolated
worker. Operators include forcing conditions, changing comparison boundaries,
switching Boolean logic, moving offsets, changing separators, omitting selectors
and disabling collection updates. The experiment runs sequentially, uses no
model calls and does not promote candidates, train the critic or update SIM.
It shares CPU, memory and disk with other processes.

Choose a function, source line or single edit. Cells show the mean signed
change from the unmodified winner in percentage points, except for the raw
exact-pair count. Full pass measures exact ordered agreement. A zero means
no measured change on these inputs. Runtime failures count separately and
never enter the averages. Each row opens the source location, operation,
elapsed time and checks for its edits. A large loss shows dependence on that
code under these interventions. It does not imply a defect or prove that
another edit at the same site will improve an unsolved book.

The private folder under experiments/runs/mutations contains manifest.json
with pinned generated code, results.jsonl with per-intervention measurements,
run.log and the dashboard's snapshot.json. No book text or extracted rows
are saved by this study. The separate mutation lock and latest link never
replace the main experiment's checkpoint or latest link.
