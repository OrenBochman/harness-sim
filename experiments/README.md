# Local experiments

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

The default is eight attempts per model, Qwen then Gemma, in one process.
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
