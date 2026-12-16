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
