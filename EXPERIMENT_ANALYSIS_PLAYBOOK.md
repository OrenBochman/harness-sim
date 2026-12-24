# Experiment analysis playbook

Short, reusable sequences for an agent that needs to inspect the harness without
loading private lexicons or book contents.

## 0. Safety boundary

Never list, search, read, index, summarize, or attach anything below `data/`.
Use only:

- `experiments/runs/*/run.log`
- `progress.json`
- `run.json`
- `scores.jsonl`
- `sim.jsonl`
- dashboard metadata
- synthetic fixtures and unit tests

If a command might recurse into the repository, add an explicit exclusion for
`data/` first.

## 1. Confirm branch and local changes

```bash
git branch --show-current
git status --short
git log --oneline --decorate -5
```

Interpretation:

- Confirm the expected branch before making changes.
- Preserve existing `M` and `??` entries unless explicitly asked to edit them.
- Do not use `git reset --hard` or discard user changes.

## 2. Find the latest experiment

```bash
ls -lt experiments/runs | head -8
latest=$(readlink -f experiments/runs/meta-latest)
printf 'LATEST=%s\n' "$latest"
```

The `meta-latest` symlink identifies the current run without opening any book
file.

## 3. Read progress safely

```bash
python - <<'PY'
import json
from pathlib import Path

p = Path('experiments/runs/meta-latest/progress.json')
d = json.loads(p.read_text())
keys = ('attempts', 'solved', 'books', 'model_seconds', 'pulls',
        'pairs', 'test_wins', 'mean_test_delta')
print({k: d.get(k) for k in keys})
PY
```

This answers “how many attempts/books/solves?” and gives model resource totals.
It does not inspect parser output or source books.

## 4. Inspect recent activity

```bash
tail -80 "$latest/run.log"
```

Search only diagnostic labels:

```bash
rg -n "Paused|Stopped|Meta stopped|Ollama error|Harness patch|restart|solved|gain" \
  "$latest/run.log" | tail -80
```

Useful interpretations:

- `gain 0.00000` means the attempt did not improve the incumbent.
- `Exact x/y` is an evaluation summary, not a request to modify the harness.
- `Harness patch rejected` means the safety gate rejected a candidate; it is not
  necessarily an experiment crash.
- `Harness changed; checkpointed` means resume is required to load new imports.

## 5. Check whether the process is alive

```bash
ps -eo pid,args | grep -E '[p]ython.*(experiment|meta)' || true
```

If a run is active and a second command must take ownership:

```bash
./experiment meta --resume --handoff \
  --harness-agent \
  --harness-model gemma4:e4b \
  --harness-threshold 3
```

If no process is active, omit `--handoff`.

## 6. Count models without loading books

```bash
python - <<'PY'
import collections, json
p = 'experiments/runs/meta-latest/scores.jsonl'
models = collections.Counter()
for line in open(p):
    try:
        row = json.loads(line)
    except json.JSONDecodeError:
        continue
    if row.get('model'):
        models[row['model']] += 1
print('models:', len(models))
print(sorted(models.items()))
PY
```

This measures model pulls, not the number of logical agents. The harness has a
coder loop and a harness loop, with optional specialist roles inside them.

## 7. Inspect harness/SIM requests

Use the request collector; do not grep raw book text:

```bash
python harness_agent.py \
  --log experiments/runs/meta-latest/scores.jsonl \
  --top 20
```

The output is aggregated by normalized request and includes count, source
attempt, book number, model, and request ID.

If generic strategy labels such as `blocks` or `accept_page` dominate, treat
that as a collector bug or weak evidence—not as a harness intervention request.

## 8. Inspect a harness intervention

```bash
if [ -f "$latest/harness-intervention.json" ]; then
  cat "$latest/harness-intervention.json"
fi
find "$latest" -maxdepth 1 -type f -name 'HARNESS_RESTART' -o -name 'stopped' -o -name 'complete'
```

Expected statuses include:

- `waiting` / `no_action`: no checkpoint or no qualifying request;
- `pending_model`: agent enabled without a patch-generation model;
- `no_patch`: model did not return a unified diff;
- `retry_scheduled`: repair failed and a harness-to-harness SIM card schedules a retry for the next block;
- `rejected`: diff failed scope or isolated tests;
- `integration_pending`: a new plugin module was added; the run continues while a linked request is queued to wire it into an active solver call site.
- `promoted`: patch passed isolated validation; `hot_load_status` distinguishes a live reload from an incompatible edit that was rolled back.
- `rolled_back`: live activation failed; the previous implementation remains active and the request is eligible for a later retry.

## 9. Validate the reversible patch agent

Harness models return a BAML-style edit object (`file`, `old`, `new`, `reason`).
The harness creates the unified diff deterministically; models are not asked to
write diff headers.

Run only its synthetic tests:

```bash
python -m unittest tests.test_harness_agent -v
python -m py_compile harness_agent.py meta_trial.py experiment.py
```

Validate a patch without changing the checkout:

```bash
python harness_agent.py --patch /tmp/harness-fix.patch
```

Promote only when explicitly authorized:

```bash
python harness_agent.py \
  --patch /tmp/harness-fix.patch \
  --request-id REQUEST_ID \
  --promote
```

Rollback by saved patch ID:

```bash
python harness_agent.py --rollback PATCH_ID
```

## 10. Replay historical harness requests offline

Extract request cards from the historical ledger. The output is ignored by
Git and contains request metadata only:

```bash
python harness_replay.py extract \
  --scores experiments/runs/meta-latest/scores.jsonl \
  --output .harness/historical_requests.jsonl
```

This queue contains only explicit harness requests. Parser recommendations are
kept separate:

```bash
python harness_replay.py extract-coder \
  --scores experiments/runs/meta-latest/scores.jsonl \
  --output .harness/historical_coder_triage.jsonl
```

Do not feed `historical_coder_triage.jsonl` to harness patch replay. It is a
coder/parser-fix queue for planning, probes, and parser edits.

Generate and test candidates without modifying the live checkout:

```bash
python harness_replay.py replay \
  --requests .harness/historical_requests.jsonl \
  --repo . \
  --model qwen2.5-coder:7b \
  --output .harness/replay-qwen7b.jsonl
```

Replay results are classified as `patch_passed`, `patch_failed`, `no_patch`, or
`model_error`. Run the same request file with several models and compare patch
pass rate, test pass rate, latency, and failure reasons before enabling a model
in the live loop.

## 11. Dashboard freshness check

```bash
python - <<'PY'
import json
from pathlib import Path
p = Path('experiments/runs/meta-latest/progress.json')
d = json.loads(p.read_text())
print('attempts:', d.get('attempts'))
print('solved:', d.get('solved'), '/', d.get('books'))
print('last progress mtime:', p.stat().st_mtime)
PY
```

If the console attempt number is newer than the dashboard, the dashboard cache
is stale. Refresh the cache or restart only the dashboard process; do not stop
the experiment unless the run itself is unhealthy.

## 12. Minimal analysis sequence

For a quick status report, run these in order:

```bash
git branch --show-current
latest=$(readlink -f experiments/runs/meta-latest)
python - <<'PY'
import json
d=json.load(open('experiments/runs/meta-latest/progress.json'))
print('attempts', d.get('attempts'), 'solved', d.get('solved'), '/', d.get('books'))
print('pulls', d.get('pulls'))
PY
tail -40 "$latest/run.log"
python harness_agent.py --log "$latest/scores.jsonl" --top 10
```

Report separately:

1. engineering progress (`solved`, exact entries, gain);
2. computational cost (tokens, seconds, model pulls);
3. diagnostic learning (requests, fishbone changes, useful probes);
4. harness learning (interventions actually applied and measured);
5. outstanding requests and next safe action.

