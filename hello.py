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

from reward import decision, reward, summarize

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


def ask(provider, task, edited, *, warmup=False, record=None, trial=1):
    prompt = task + ('\n' + EDIT if edited else '')
    started = perf_counter()
    answer, stats = generate(provider, task, prompt, edited, warmup=warmup)
    if provider != 'demo':
        stats.update(wall_ms=(perf_counter() - started) * 1000,
                     timestamp=datetime.now(timezone.utc).isoformat(),
                     provider=provider, task=task,
                     variant='warmup' if warmup else ('edited' if edited else 'plain'),
                     passed=None if warmup else answer == dict(TRAIN + TEST)[task])
        counts = [stats.get(k) for k in ('input_tokens', 'output_tokens')]
        stats['tokens'] = None if None in counts else sum(counts)
        stats['trial'] = None if warmup else trial
        if not warmup and stats['tokens'] is not None:
            stats['reward'] = reward(stats['passed'], stats['tokens'], stats['wall_ms'])
        if record is not None:
            record.update(stats)
        with METRICS.open('a') as log:
            print(json.dumps(stats), file=log)
        print(f"  {stats['wall_ms']:.1f} ms wall", end='')
        if stats.get('load_ms') is not None:
            print(f", {stats['load_ms']:.1f} ms load", end='')
        print(f", tokens in/out {stats.get('input_tokens')}/{stats.get('output_tokens')}")
    return answer


def generate(provider, task, prompt, edited, *, warmup=False):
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
        if warmup:
            body['options']['num_predict'] = 32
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


def compare(provider, cases, trials=1):
    if trials < 1:
        raise ValueError('Expected at least one trial')
    rows = [[], []]
    for trial in range(1, trials + 1):
        for task, expected in cases:
            print(f'Trial {trial}/{trials} — {task}')
            for edited in ((False, True) if trial % 2 else (True, False)):
                row = {}
                answer = ask(provider, task, edited, record=row, trial=trial)
                row['passed'] = answer == expected
                rows[edited].append(row)
                print('  ', 'edited' if edited else 'plain', repr(answer),
                      'pass' if row['passed'] else 'fail')
    summary = summarize(rows)
    for name in ('plain', 'edited'):
        arm = summary[name]
        print(f"{name}: {arm['correct']}/{summary['n']} reward={arm['reward']:.4f}")
    return summary


def train(provider, path=MEMORY, trials=1):
    summary = compare(provider, TRAIN, trials)
    lesson = dict(schema='hello/2', source=provider, candidate='answer-only',
                  summary=summary, accepted=decision(summary))
    if provider == 'ollama':
        lesson['model'] = os.environ.get('OLLAMA_MODEL')
    path.write_text(json.dumps(lesson, indent=2) + '\n')
    print('Saved:', path, '—', 'accept edit' if lesson['accepted'] else 'keep baseline')
    return lesson


def check(provider, path=MEMORY, trials=1):
    lesson = json.loads(path.read_text())
    if lesson.get('schema') == 'hello/1':
        if lesson.get('plain') not in (0, 1) or lesson.get('edited') not in (0, 1):
            raise ValueError('Invalid scores')
        accepted = lesson['edited'] > lesson['plain']
    elif lesson.get('schema') == 'hello/2':
        accepted = decision(lesson['summary'])
    else:
        raise ValueError('Unknown lesson version')
    if (lesson.get('candidate') != 'answer-only'
            or lesson.get('source') not in ('demo', 'ollama', 'codex')
            or lesson.get('accepted') is not accepted):
        raise ValueError('Unrecognized or inconsistent lesson')
    print(f"Source: {lesson['source']} → target: {provider}")
    if not accepted:
        print('No improvement on the greeting. No edit to transfer.')
        return
    summary = compare(provider, TEST, trials)
    print('Held out:', 'favor edit' if decision(summary) else 'keep baseline')
    return summary['plain']['correct'], summary['edited']['correct']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=['train', 'check'])
    parser.add_argument('provider', choices=['demo', 'ollama', 'codex'], default='demo', nargs='?')
    parser.add_argument('--warmup', action='store_true', help='Run an unscored Ollama prompt first')
    parser.add_argument('--trials', type=int, default=1, help='Paired repetitions per task')
    args = parser.parse_args()
    if args.trials < 1:
        parser.error('--trials must be positive')
    if args.warmup and args.provider != 'ollama':
        parser.error('--warmup requires ollama')
    if args.provider == 'demo':
        print('Scripted demo • no model calls')
    try:
        if args.warmup:
            print('Warm-up:', os.environ.get('OLLAMA_MODEL'))
            ask('ollama', 'Reply with OK.', False, warmup=True)
        (train if args.step == 'train' else check)(args.provider, trials=args.trials)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))
