# Local experiments

[Continuous multi-book study, pause and resume](META.md) · `./experiment meta --open`

From the project root, use the existing lexicon virtual environment,
Bubblewrap, local Ollama and a book with a saved Parquet reference.
Confirm the book number first. These commands run independently of chat.

```sh
./experiment run --book 14 --model gemma --attempts 8 --open
# In a second terminal
tail -F experiments/runs/latest/run.log
```

The runner prints each generation start and result, and serves the monitor
on 127.0.0.1 during the trial. The default port is 8765. If busy, use the
printed URL. Omit --open to skip launching a browser or use --no-web for
terminal-only runs. To keep a dashboard open across runs, start it once
and use --no-web on subsequent runs.

```sh
./experiment watch --open
# Another terminal
./experiment run --book 14 --model both --attempts 160 --memory one --no-web
```

If a dashboard is already running in another terminal, add `--no-web` to a
resume or handoff command as well. The study shares run files with the
existing viewer and does not need a second dashboard server.

Use Ctrl-C in the runner to stop and retain partial scores. Closing the
browser does not stop the runner. Close the watch process with Ctrl-C.
For unattended execution on Linux, launch from your own shell with

```sh
mkdir -p experiments/runs
nohup ./experiment run --book 14 --attempts 160 > experiments/runs/launcher.log 2>&1 </dev/null &
```

Each invocation creates a timestamped directory under experiments/runs,
ignored by Git. The latest symlink points to the most recently started run.
Use the printed folder path to keep following a specific run. The dashboard
updates every three seconds. Click a reward to jump to that model's best
attempt, or click an attempt to see the SIM input. IDs span both models.

- run.log records progress and errors. scores.jsonl contains structured results.
- run.json records settings. complete or stopped indicates how a run ended.
- N.prompt.txt and N.code.txt store the request and extracted submission.
  Treat all model output as untrusted. Never run generated programs directly.
- memory-N.txt is a retrospective multi-message summary. Consult the numbered
  prompts for what was actually sent.

## Segmented journal storage

The active score, SIM, and learning JSONL files keep a 30-row append window.
Full windows rotate to immutable segments and compact into Zstandard Parquet
parts of about 1,020 rows. Readers combine Parquet history, pending segments,
and the active JSONL tail. A segment is removed only after its Parquet part and
manifest entry are committed.

For a stopped run, convert any legacy monolithic journals with:

```sh
./experiment journal migrate --run meta-latest
```

List runs with scored records, excluding unscored runs, and query only scored
rows with:

```sh
./experiment journal runs
./experiment journal query --run meta-latest --stream scores.jsonl --scored-only --summary
```

`journal query --limit N` returns the newest N matching rows in chronological
order. A zero score is still scored; rows without a score result are filtered
out. The migration command refuses to run while the meta-study lock is held.

The default is eight attempts per model, rotating Qwen and Gemma in one process.
Each invocation starts empty. Select --model qwen or --model gemma for one.
With --memory one, each call receives at most one historical experience.
Explore reads the last outcome, repair the last evaluated candidate, and
refine/compress the highest-scoring evaluated candidate. Eligible Python is
reformatted without comments and limited to 1,800 characters. This is
automatic retrieval. The model cannot query the log. With --memory none,
no experiences are sent, though bandit scores still guide policy selection.
Both use code-only instructions and a default output budget of 1,024 tokens
for Gemma and 560 for Qwen. Override with --limit. The legacy --memory full
uses the earlier five-note prompt and defaults to 560 for both models.
The context setting remains 4,096. Output caps and syntax errors are
reported separately when a generation leaves a code fence open.

## Gemma syntax probe

Replay selected Gemma turns from a completed two-model SIM archive. These
commands use saved anonymous diagnostics and submissions, with no EPUB,
Parquet access or generated-code execution. Use fresh destination names.
Probe logs measure parseable extract functions, not extraction quality.

```sh
.venv/bin/python -Bu gemma_probe.py experiments/runs/sim320 experiments/runs/replay-a 13 14 15
.venv/bin/python -Bu gemma_probe.py experiments/runs/sim320 experiments/runs/replay-b 13 14 15 --controls
```

The first command pairs the historical prompt with single-message code-only
mode. The second changes only style or only retrieval. All four use the same
per-attempt seed and temperature, with a 1,024-token output limit. Read the
probe's scores.jsonl directly. The dashboard lists extraction trials only.

## Blocked runs and harness repair

```sh
./experiment run --book 14 --model qwen35 --attempts 12 --open
./experiment run --book 14 --model all --attempts 12 --schedule blocked --fixed-harness
```

Use qwen3.5:4b or qwen3.5:9b individually. The qwen35 group runs those two
in that order. The four group adds Qwen 2.5 Coder 7B first and Gemma 4 E4B last.
The all group appends robit/ornith:9b as the fifth model. Select it alone
with --model ornith or --model robit/ornith:9b. Thinking is disabled for
Ornith, Qwen 3.5 and Gemma 4 to reserve output space for the parser.
The default both still selects the original pair. Install selected tags in
Ollama first. The attempt count is per model. Each model retains its own
bandit and harness settings across visits. Parser memory is shared within a run.

- sequential consumes the entire budget before switching.
- blocked rotates after ceil(attempts/3) trials per model.
- adaptive (default) starts with the same block length k. For each model
  with a previous switch sample, estimate the block needed to keep loading
  near 10% of runtime as ceil(9 × median switch load / median non-load time).
  Average this estimate with k, round up and clamp between ceil(k/2) and 2k.
  The remaining model budget is always an upper bound. Ollama load_duration
  approximates switch cost. The initial cold start is excluded from switch
  samples. Models may remain resident, making a revisit cheap.

Follow the three steps with `tail -F experiments/runs/latest/sim.jsonl`.
The planner and reviewer are local rules. Only the parser calls Ollama.

1. Plan from per-model bandit results, pending harness repairs and shared
   experiences. A fresh model can refine an existing nonempty candidate.
   The prompt file contains the selected SIM and code.
2. Generate and evaluate the parser, then record source, errors and score.
3. Review the result. After three consecutive failures of the same class
   on a model, move full memory to one, then request compression for output
   caps, repair for errors or exploration for extraction failures. Output
   caps also raise the budget by 256 up to 1,536 unless --limit pins it.
   After six such failures and each additional three, adaptive scheduling
   yields the block early. A later visit uses the remaining attempts.
   The next result on that model records the reward delta. No code files,
   scoring rules or isolation settings are modified by the model.

Use --fixed-harness to disable these controller changes and bootstrap,
and --schedule blocked for fixed blocks. The dashboard compares new
runnable ASTs on the first attempt after a switch with those immediately
after a within-model policy change. A runnable submission may return no
entries. These descriptive rates can reflect ordering, shared memory and
changing policy. They do not establish a causal effect of switching.

## Preflight, timing and passing solutions

Adaptive runs inspect generated Python before the isolated worker runs.
The preflight check fixes a specific list/string mismatch in a generator
or list comprehension passed to a string literal's join method. For example,
it changes `' '.join(t.get_text().split() for t in tags)` to
`' '.join(' '.join(t.get_text().split()) for t in tags)`. Original submissions
are kept as N.original.txt when changed. N.code.txt is the evaluated version.
The scores and parser events include preflight_lines. This narrow fix cannot
guarantee that the intended text was extracted. Use --fixed-harness for
an unassisted control. Candidate code still runs only in the isolated worker.

All SIM trials record raw_reward before the runtime penalty. Let t be the
attempt duration less the Ollama load duration, and m the median t of
prior attempts for this model in this run. The first attempt uses m = t.
The reward is max(0, raw_reward - 0.01 × t / (t + m)). At typical speed
this costs 0.005. A perfect extraction always outranks a partial one.
The penalty influences policy selection and candidate ranking. Model
budgets remain fixed. evaluation_seconds measures the worker call including
startup, HTML parsing and serialization. It is not a parser-only benchmark.

winner.txt holds the best passing candidate by adjusted score. Adaptive
runs with memory switch to low-temperature simplification when the winning
code fits in a single compact message. Regressions cannot replace the winner.
Other attempts remain in the log. For generalization studies, separate
whole books by layout family, learn patterns only on development books,
freeze them before testing, and report exact matches and extra rows on
unseen books separately. Never send book text or reference rows to a model.
