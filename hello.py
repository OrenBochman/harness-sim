"""One prompt edit, one portable decision, one independent check."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.request import Request, urlopen

TRAIN = [('Say hello to the world, with a comma and exclamation mark.', 'Hello, world!')]
TEST = [('What is 2 + 3?', '5'), ('Uppercase the word cat.', 'CAT')]
EDIT = 'Reply with the answer alone. Omit introductions and explanations.'
MEMORY = Path('lesson.json')


def ask(provider, task, edited):
    prompt = task + ('\n' + EDIT if edited else '')
    if provider == 'demo':
        # Deliberately scripted. This exercises the protocol, not model quality.
        answer = dict(TRAIN + TEST)[task]
        return answer if edited else 'Sure! ' + answer
    if provider == 'ollama':
        model = os.environ.get('OLLAMA_MODEL')
        if not model:
            raise ValueError('Set OLLAMA_MODEL to an installed model name.')
        body = dict(model=model, prompt=prompt, stream=False, options={'temperature': 0})
        req = Request('http://127.0.0.1:11434/api/generate', json.dumps(body).encode(),
                      {'Content-Type': 'application/json'})
        with urlopen(req, timeout=90) as response:
            return json.load(response)['response'].strip()
    if provider == 'codex':
        with tempfile.TemporaryDirectory() as directory:
            reply = Path(directory) / 'answer'
            subprocess.run(['codex', 'exec', '--ephemeral', '--sandbox', 'read-only',
                            '--skip-git-repo-check', '-o', str(reply), '-'],
                           cwd=directory, input=prompt, text=True, check=True,
                           timeout=120, stdout=subprocess.DEVNULL)
            return reply.read_text().strip()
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
    args = parser.parse_args()
    if args.provider == 'demo':
        print('Scripted demo • no model calls')
    try:
        (train if args.step == 'train' else check)(args.provider)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))
