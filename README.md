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
