# Harness SIM · Hello, world!

Can a single prompt edit that helped on one task travel to another task or model?
This CLI uses Python 3.10+ with no packages, server or account required for the demo.

```sh
python3 hello.py train
python3 hello.py check
```

**Train** asks for a greeting twice, first plain and then with an instruction
to return only the answer. The judge checks for exactly `Hello, world!` after
trimming outer whitespace. Only a strict improvement earns adoption.
Each train run replaces the local `lesson.json` with the provider, two scores,
edit identifier and decision. The program defines the edit, so the file
doesn't carry executable code, prompt text or answers.

**Check** reads the decision in a fresh process. If accepted, it compares the
two prompts on arithmetic and uppercase conversion without updating the file.
Expect a scripted 0/2 → 2/2 in demo mode. The demo knows the answers.
It tests plumbing only. Run `python3 -m unittest -q` to exercise ties and losses.

## First live experiment

With a running Ollama server, set OLLAMA_MODEL to an installed model name.
For Codex, use a signed-in CLI supporting ephemeral read-only runs.

```sh
python3 hello.py train ollama
python3 hello.py check codex
```

Training makes two calls. Checking makes four if the edit was accepted,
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
python3 hello.py train ollama --warmup
python3 hello.py check ollama
```

Run each model in its own working directory to preserve separate lessons.
The optional warm-up sends one extra unscored prompt. It may include a
cold load if the model was absent from memory. Ollama has a 600-second
socket timeout and a five-minute keep-alive. Finish both commands before
switching models. Check still skips held-out tasks when the greeting ties
or gets worse.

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

Compare both accuracy and cost. One warm sample per variant is a smoke
test, and the second prompt can benefit from prefix caching.
