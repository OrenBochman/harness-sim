"""One prompt edit, one portable decision, one independent check."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
from datetime import datetime, timezone
from time import perf_counter
from urllib.request import Request, urlopen

TRAIN = [('Say hello to the world, with a comma and exclamation mark.', 'Hello, world!')]
TEST = [('What is 2 + 3?', '5'), ('Uppercase the word cat.', 'CAT')]
EDIT = 'Reply with the answer alone. Omit introductions and explanations.'
MEMORY = Path('lesson.json')


METRICS = Path('metrics.jsonl')


def ollama_metrics(data):
    stats = {'model': data['model'], 'input_tokens': data.get('prompt_eval_count'),
             'output_tokens': data.get('eval_count')}
    for field in ('total', 'load', 'prompt_eval', 'eval'):
        ns = data.get(field + '_duration')
        stats[field + '_ms'] = None if ns is None else ns / 1_000_000
    if stats['eval_ms'] and stats['output_tokens'] is not None:
        stats['tokens_per_second'] = 1000 * stats['output_tokens'] / stats['eval_ms']
    return stats


def codex_metrics(stdout):
    stats = {}
    for line in stdout.splitlines():
        event = json.loads(line)
        if event.get('type') == 'turn.completed':
            usage = event.get('usage') or {}
            for name in ('input_tokens', 'cached_input_tokens', 'output_tokens'):
                if usage.get(name) is not None:
                    stats[name] = stats.get(name, 0) + usage[name]
    return stats


def ask(provider, task, edited, *, warmup=False):
    prompt = task + ('\n' + EDIT if edited else '')
    started = perf_counter()
    answer, stats = generate(provider, task, prompt, edited)
    if provider != 'demo':
        stats.update(wall_ms=(perf_counter() - started) * 1000,
                     timestamp=datetime.now(timezone.utc).isoformat(),
                     provider=provider, task=task,
                     variant='warmup' if warmup else ('edited' if edited else 'plain'),
                     passed=None if warmup else answer == dict(TRAIN + TEST)[task])
        with METRICS.open('a') as log:
            print(json.dumps(stats), file=log)
        print(f"  {stats['wall_ms']:.1f} ms wall", end='')
        if stats.get('load_ms') is not None:
            print(f", {stats['load_ms']:.1f} ms load", end='')
        print(f", tokens in/out {stats.get('input_tokens')}/{stats.get('output_tokens')}")
    return answer


def generate(provider, task, prompt, edited):
    if provider == 'demo':
        # Deliberately scripted. This exercises the protocol, not model quality.
        answer = dict(TRAIN + TEST)[task]
        return (answer if edited else 'Sure! ' + answer), {}
    if provider == 'ollama':
        model = os.environ.get('OLLAMA_MODEL')
        if not model:
            raise ValueError('Set OLLAMA_MODEL to an installed model name.')
        body = dict(model=model, prompt=prompt, stream=False, keep_alive='5m',
                    options={'temperature': 0})
        req = Request('http://127.0.0.1:11434/api/generate', json.dumps(body).encode(),
                      {'Content-Type': 'application/json'})
        with urlopen(req, timeout=600) as response:
            data = json.load(response)
            return data['response'].strip(), ollama_metrics(data)
    if provider == 'codex':
        with tempfile.TemporaryDirectory() as directory:
            reply = Path(directory) / 'answer'
            run = subprocess.run(['codex', 'exec', '--json', '--ephemeral', '--sandbox', 'read-only',
                            '--skip-git-repo-check', '-o', str(reply), '-'],
                           cwd=directory, input=prompt, text=True, check=True,
                           timeout=120, stdout=subprocess.PIPE)
            return reply.read_text().strip(), codex_metrics(run.stdout)
    raise ValueError('Unknown provider')


def compare(provider, cases):
    scores = [0, 0]
    for task, expected in cases:
        print(task)
        for edited, label in enumerate(('plain', 'edited')):
            answer = ask(provider, task, bool(edited))
            passed = answer == expected
            scores[edited] += int(passed)
            print(f"  {label:6} {answer!r}  {'pass' if passed else 'fail'}")
    return scores


def train(provider, path=MEMORY):
    plain, edited = compare(provider, TRAIN)
    lesson = dict(schema='hello/1', source=provider, candidate='answer-only',
                  plain=plain, edited=edited, accepted=edited > plain)
    path.write_text(json.dumps(lesson, indent=2) + '\n')
    print('Saved:', path, '—', 'accept edit' if lesson['accepted'] else 'keep baseline')
    return lesson


def check(provider, path=MEMORY):
    lesson = json.loads(path.read_text())
    if (lesson.get('schema') != 'hello/1' or lesson.get('candidate') != 'answer-only'
            or lesson.get('source') not in ('demo', 'ollama', 'codex')
            or lesson.get('plain') not in (0, 1) or lesson.get('edited') not in (0, 1)
            or lesson.get('accepted') is not (lesson['edited'] > lesson['plain'])):
        raise ValueError('Unrecognized or inconsistent lesson')
    print(f"Source: {lesson['source']} → target: {provider}")
    if not lesson['accepted']:
        print('No improvement on the greeting. No edit to transfer.')
        return
    plain, edited = compare(provider, TEST)
    result = 'improved' if edited > plain else 'tied' if edited == plain else 'regressed'
    print(f'Held out: {plain}/{len(TEST)} → {edited}/{len(TEST)} ({result})')
    return plain, edited


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=['train', 'check'])
    parser.add_argument('provider', choices=['demo', 'ollama', 'codex'], default='demo', nargs='?')
    parser.add_argument('--warmup', action='store_true', help='Run an unscored Ollama prompt first')
    args = parser.parse_args()
    if args.warmup and args.provider != 'ollama':
        parser.error('--warmup requires ollama')
    if args.provider == 'demo':
        print('Scripted demo • no model calls')
    try:
        if args.warmup:
            print('Warm-up:', os.environ.get('OLLAMA_MODEL'))
            ask('ollama', 'Reply with OK.', False, warmup=True)
        (train if args.step == 'train' else check)(args.provider)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))
