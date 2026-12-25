# Harness SIM

[Project specification](PROJECT.md) · [Why the study stalled](STUDY_AUDIT.md) · [Prioritized checklist](TODO.md) · [Experiment analysis playbook](EXPERIMENT_ANALYSIS_PLAYBOOK.md)

[Continuous multi-book study, pause and resume](experiments/META.md) · `./experiment meta --open`

[Local EPUB lexicons, privacy controls and Parquet lookup](LEXICON.md)

## Swappable harness runtime

The lightweight runtime keeps model and tool integrations behind plugins. A
plugin is addressed as `module:function`, which also makes it straightforward
to load from a future YAML manifest:

```python
from harness import Context, run_agent

ctx = Context()
ctx.plugin("plugins:ollama_plugin", {"model": "qwen3:14b"})
ctx.plugin("plugins:bash_tool_plugin")
ctx.plugin("plugins:logger_plugin")

print(run_agent(ctx, "List the files in the current directory."))

# Hot-swap without restarting the process. The previous plugin is disposed.
ctx.plugin("plugins:ollama_plugin", {"model": "gemma4:e4b"})
```

`Context.plugin()` returns a lifecycle handle whose `dispose()` method can be
used for an explicit swap. The runtime is intentionally independent of the
long-running lexicon experiment, so it can first be tested with toy agents and
then used as the integration layer for coder, reviewer, and harness agents.

Responses can be checked by the BAML plugin before a caller accepts them:

```python
ctx.plugin("plugins:baml_plugin", {"contracts": {"answer": {
    "type": "object", "additionalProperties": False,
    "required": ["answer"], "properties": {"answer": {"type": "string"}}
}}})
run_agent(ctx, "Return JSON", contract="answer")
```

The Ollama plugin may pass the same schema to the provider for constrained
generation, but the BAML plugin validates the returned text locally as the
final safety gate. The harness repair agent now uses this path for its edit
contract. Role-specific soft prompt revisions live in `harness.prompts.json`;
the solver reads and hashes them at each agent-call boundary, so a validated
prompt update applies on the next call without restarting the run.

The checked-in `harness.manifest.json` is the equivalent configuration form;
use `Context().load_manifest("harness.manifest.json")` to load it.

## Codex with a local Ollama coding model

The harness fixer can use Codex CLI as its coding agent while keeping Ollama as
the local model provider. Codex runs through `scripts/private-agent`, uses a
read-only workspace, and returns the same structured proposal that the harness
validates and promotes. This backend is opt-in; the normal direct Ollama backend
remains the default. Install Codex CLI and Ollama, have the Ollama service
running with the selected model available, and install Bubblewrap (`bwrap`) for
the private data mask.

```sh
./experiment meta --resume --harness-agent \
  --harness-backend codex-ollama --harness-model qwen2.5-coder:7b
```

The adapter invokes `ollama launch codex` with `exec` arguments. Ollama's
launcher refreshes the model catalog and supplies a Codex profile for the
session, as described in [Ollama's Codex integration guide](https://github.com/ollama/ollama/blob/main/docs/integrations/codex.mdx).

## Local experiment monitor

[Run a trial and follow its logs](experiments/README.md) from the project root.

```sh
./experiment watch --open
# Or start a trial with its own dashboard
./experiment run --book 14 --model gemma --attempts 8 --open
# Rotate Qwen 3.5 4B and 9B in adaptive blocks
./experiment run --book 14 --model qwen35 --attempts 12 --open
# Follow in a second terminal
tail -F experiments/runs/latest/run.log
```

Before promoting a harness change, run the deterministic compatibility checks
and provide an explicit short real-book smoke command. The command must write
its run artifacts under the dashboard root and finish with a `complete` marker;
the gate rejects nonzero exits, stopped/interrupted runs, and stale dashboards.

```sh
python3 release_gate.py \
  --smoke-command './experiment run --book 5 --model qwen --attempts 1 --no-web'
```

Use `--dashboard-root` when the smoke run is isolated in a temporary or
alternate runs directory.

## Hello, world!

Can a single prompt edit that helped on one task travel to another task or model?
This CLI uses Python 3.10+ with no packages, server or account required for the demo.

```sh
python3 hello.py train
python3 hello.py check
```

**Train** asks for a greeting in pairs, once plain and once with an instruction
to return only the answer. The judge checks for exactly `Hello, world!` after
trimming outer whitespace. Accuracy comes first, with efficiency breaking ties.
Each train run replaces the local `lesson.json` with the provider, two scores,
edit identifier and decision. The program defines the edit, so the file
doesn't carry executable code, prompt text or answers.

**Check** reads the decision in a fresh process. If accepted, it compares the
two prompts on arithmetic and uppercase conversion without updating the file.
Expect a scripted 0/2 → 2/2 in demo mode. The demo knows the answers.
It tests plumbing only. Run `python3 -m unittest discover -s tests -t . -q` to exercise ties and losses.

## First live experiment

With a running Ollama server, set OLLAMA_MODEL to an installed model name.
For Codex, use a signed-in CLI supporting ephemeral read-only runs.

```sh
python3 hello.py train ollama
python3 hello.py check codex
```

With default settings, training makes two calls. Checking makes four if the edit was accepted,
otherwise zero. Both commands accept either provider. Codex can consume
your allowance. Only the hardcoded toy tasks and optional edit are supplied
as prompts. The CLI runs in a temporary directory.

A tie on the greeting is a useful outcome. The baseline may already be
perfect. Record ties and losses alongside wins. Before expanding scope,
repeat with real providers and more unseen examples to check whether any
gain survives. This is a one-edit experiment inspired by SIM, without
weight training, reinforcement learning, multiple agents or an authoring UI.

## Measuring a local model

```sh
export OLLAMA_MODEL=qwen3.5:4b
python3 hello.py train ollama --warmup --trials 3
python3 hello.py check ollama --trials 3
```

Run each model in its own working directory to preserve separate lessons.
The optional warm-up sends one extra unscored prompt capped at 32 generated tokens. It may include a
cold load if the model was absent from memory. Ollama has a 600-second
socket timeout and a five-minute keep-alive. Finish both commands before
switching models. Check still skips held-out tasks when training rejects
the edit.

Each successful live request appends a row to local `metrics.jsonl`.
The CLI shows wall time and input/output tokens. The log also records
the UTC completion time, provider, task, variant and exact-match outcome.
Warm-ups have a null outcome. Scripted demo runs produce no metrics.

* Ollama reports the model, prompt and generated token counts, server
  total, load, prompt evaluation and generation times in milliseconds
  after conversion. Generation tokens per second use only eval time.
  Wall time already includes loading. Avoid adding them together.
* Codex uses completed-turn usage events. Cached input is a subset of
  input. Wall time includes starting the CLI. Missing fields are absent
  or null. Model tokenizers differ, so counts aren't directly equivalent.

## Reward and decision

Each correct response earns the following score, with wrong answers
earning zero. Tokens include both input and output. Latency uses measured
wall time in milliseconds. The optional warm-up receives no score.

```text
0.80 + 0.10 / (1 + tokens / 100) + 0.10 / (1 + wall_ms / 1000)
```

The 100-token and one-second reference points each give half of the
corresponding efficiency bonus. These are initial choices for short tasks.
If a provider omits usage on any request, both arms use accuracy alone.
Token usage and latency can correlate, so a shorter generation may benefit
both components.

1. Prefer the arm with more exact matches, even if its mean reward is lower.
2. With equal nonzero accuracy, accept only if the mean reward improves
   by more than 0.005. This margin is a heuristic for small fluctuations.
3. Keep the original for two failing arms or an inconclusive result.

Each trial evaluates both variants on each task. Odd trials start plain,
even trials start edited. Use an even count for perfectly balanced order.
Three trials cost six training calls plus one optional warm-up, then twelve
held-out calls if accepted. The default remains one trial. Repeated calls
at temperature zero measure runtime variability on fixed prompts, with
possible cache effects. They do not establish generalization to new tasks.

The hello/2 lesson records the model for Ollama and a summary per arm
with mean reward, correct count, mean tokens and median wall time.
Check can also read older hello/1 decisions. It reports the held-out
preference without modifying the lesson. Inspect trial numbers, rewards
and individual costs in metrics.jsonl.
