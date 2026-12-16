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
