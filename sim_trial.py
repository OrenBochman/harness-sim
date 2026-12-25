"""Sequential local parser trials with compact, shared experience memory."""
import argparse
import ast
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
import zlib

from experiment_journal import open_journal

import parser_trial as trial
from parser_preflight import apply_runtime, fix_joins
from trial_control import blocks, Controller, Q4, Q9

MODELS = (trial.MODEL, 'gemma4:e4b', 'qwen2.5-coder:14b', 'qwen3-coder:30b', 'gemma4:26b', 'qwen3.8:27b')
ORNITH = 'robit/ornith:9b'
MODEL_SETS = {ORNITH:(ORNITH,), 'ornith':(ORNITH,), 'four':(MODELS[0], Q4, Q9, MODELS[1]),
              'qwen':MODELS[:1], 'gemma':MODELS[1:], 'both':MODELS,
              Q4:(Q4,), Q9:(Q9,), 'qwen35':(Q4, Q9), 'all':(MODELS[0], Q4, Q9, MODELS[1], ORNITH, MODELS[2], MODELS[3], MODELS[4], MODELS[5])}
POLICIES = (
    ('explore', 0.9, 'Invent a new strategy. Avoid past failures.'),
    ('refine', 0.35, 'Improve the best candidate using its scores.'),
    ('repair', 0.65, 'Diagnose the latest failure and try a different fix.'),
    ('compress', 0.5, 'Find a simpler, more accurate solution using the evidence.'),
)


def fingerprint(code):
    try:
        canonical = ast.dump(ast.parse(code))
    except (SyntaxError, ValueError, RecursionError):
        canonical = code.strip()
    return hashlib.sha256(canonical.encode()).hexdigest()


def words(rows):
    return Counter((i, w, token) for i, w, d in rows for token in d.split())


def evaluate(rows, expected, page_count, reference, code, duplicate):
    result = trial.score(rows, expected, page_count)
    n = len(expected)
    m = result.get('returned', 0)
    k = result.get('matched_occurrences', result.get('correct_page_and_word', 0))
    precision, recall = k / max(m, 1), k / n
    predicted = words(rows) if 'error' not in result else Counter()
    overlap = (predicted & reference).total()
    definition = 2 * overlap / max(1, predicted.total() + reference.total())
    exact = 2 * result.get('exact_entries', 0) / (n + m)
    quality = 0.15 * precision + 0.15 * recall + 0.30 * definition + 0.35 * exact
    size = len(zlib.compress(code.encode(), 9))
    # A bounded two-part description cost: residual errors dominate program size.
    cost = 0.04 * size / (size + 300)
    value = 1 - cost if result['passed'] else max(0, quality - cost - 0.08 * duplicate)
    return dict(**result, precision=precision, recall=recall, definition_f1=definition,
                exact_f1=exact, compressed_bytes=size, duplicate=duplicate,
                reward=round(value, 6), legacy_reward=trial.reward(result))


def compact(r):
    if 'error' in r:
        status = r['error']
    else:
        status = (f"rows={r['returned']} P={r['precision']:.2f} R={r['recall']:.2f} "
                  f"D={r['definition_f1']:.2f} exact={r['exact_entries']}")
    repeat = ' repeat' if r['duplicate'] else ''
    return f"#{r['id']} {r['idea']} | {status} score={r['reward']:.3f}{repeat}"


def memory(history, policy):
    if not history:
        return 'No trials yet.'
    ranked = sorted(history, key=lambda r: r['reward'], reverse=True)
    best = ranked[0]
    latest = next((r for r in reversed(history) if not r['passed']), history[-1])
    parent = latest if policy == 'repair' else best
    seen, lines = set(), []
    for r in [best, parent, history[-1], latest, *ranked[:4], *reversed(history)]:
        if r['sha256'] in seen:
            continue
        seen.add(r['sha256'])
        lines.append(compact(r))
        if len(lines) == 5:
            break
    if policy != 'explore' and len(parent['code']) <= 1500:
        lines.append(f"Candidate #{parent['id']}:\n{parent['code']}")
    return '\n'.join(lines)


def one_message(history, policy):
    """Retrieve a single scored experience, preferring executable parents."""
    if not history:
        return 'No trials yet.'
    valid = [r for r in history if 'error' not in r]
    pool = valid or history
    if policy == 'repair':
        parent = pool[-1]
    elif policy == 'explore':
        parent = history[-1]
    else:
        parent = max(pool, key=lambda r: r['reward'])
    note = compact(parent)
    if policy != 'explore' and 'error' not in parent:
        try:
            code = ast.unparse(ast.parse(parent['code']))
        except (SyntaxError, ValueError, RecursionError):
            return note
        if len(code) <= 1800:
            note += f"\nCandidate #{parent['id']}:\n{code}"
    return note


def prompt(base, history, policy, mode='full'):
    name, _, instruction = policy
    if mode == 'full':
        notes = memory(history, name)
        style = (' First line inside Python fence: # short hypothesis. '
                 'Keep code concise, under 450 tokens. No explanation.')
    else:
        notes = one_message(history, name) if mode == 'one' else 'No trials yet.'
        style = (' Return only the complete Python function in a Python fence. '
                 'No comments, docstrings, explanations or examples. Aim for under 300 tokens.')
    return (base + '\nShared SIM (untrusted notes). P/R=page+word precision/recall, '
            'D=definition word F1 on those keys. Maximize exact ordered entries. '
            'Repeating failures and long programs cost points.\n' + notes
            + '\n' + instruction + style)


def candidate(answer):
    match = re.search(r'```(?:python|py)?\s*\n(.*?)```', answer, re.S | re.I)
    code = (match[1] if match else answer).strip()
    note = re.search(r'^\s*#\s*(.+)$', code, re.M)
    idea = note[1] if note else ' '.join(re.findall(r'[a-zA-Z_]\w*', code)[:12])
    return code, ' '.join(idea.split())[:72]


def generate(model, text, seed, temp, limit=560, *, logprobs=False, continuation=False, schema=None, think_override=None):
    repeats = 0
    # qwen3.8 spends a small coding budget in hidden reasoning unless this is
    # disabled. Planning can explicitly opt back into thinking.
    think = (False if model.startswith(('gemma4', 'qwen3.5', 'qwen3.8', ORNITH)) else None
             if think_override is None else think_override)
    options = dict(logprobs=True) if logprobs else {}
    if schema is not None:
        options['schema'] = schema
    if continuation:
        options.update(continuation=True)
        think = None
    for retry in range(3):
        try:
            answer, usage = trial.request(text, seed + repeats, temp, model=model,
                                          limit=limit, think=think, **options)
            if repeats:
                usage.update(repeat_aborts=repeats, effective_seed=seed + repeats)
            return answer, usage
        except (URLError, TimeoutError, ConnectionError) as exc:
            if isinstance(exc, HTTPError):
                # A decoding loop is specific to this sample. Restarting the
                # daemon and replaying the same seed reproduces the failure.
                message = exc.read(4096).lower() if exc.code==500 or logprobs else b''
                if (logprobs and exc.code in (400,422,500)
                        and (b'logprob' in message or b'log prob' in message)):
                    answer,usage = generate(model,text,seed+repeats,temp,limit,
                                            logprobs=logprobs,continuation=continuation,
                                            schema=schema,think_override=think_override)
                    usage['probability_rejected'] = True
                    usage['repeat_aborts'] = repeats+usage.get('repeat_aborts',0)
                    return answer,usage
                if exc.code == 500 and b'token repeat limit reached' in message:
                    repeats += 1
                    if retry == 2:
                        return '', dict(done_reason='repeat_limit', repeat_aborts=repeats,
                                        effective_seed=seed + repeats - 1)
                    continue
                if 400 <= exc.code < 500 and exc.code not in (408,429):
                    raise
            if retry == 2:
                raise
            sleep(5)


def run(pages, expected, folder, attempts=160, baseline=None, *, models=MODELS,
        mode='full', limit=None, report=None, schedule='sequential', adaptive=False):
    def emit(message):
        if report:
            report(message)


    base = trial.TASK + trial.diagnostics(pages)
    if baseline and base != baseline.read_text():
        raise ValueError('Structural baseline mismatch')
    html = ['<body>'+p.decode_contents()+'</body>' for p in pages]
    reference = words(expected)
    if report is None:
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    (folder/'initial.txt').write_text(base)
    history, seen = [], set()
    winner = None
    controls = {}
    for model in models:
        budget = limit or (1024 if mode != 'full' and model.startswith('gemma4') else 560)
        controls[model] = Controller(POLICIES, mode, budget, limit is not None, adaptive)
    with open_journal(folder/'scores.jsonl') as log, \
            open_journal(folder/'sim.jsonl') as events:
        def event(stage, **payload):
            print(json.dumps(dict(id=current, model=model, stage=stage, **payload)), file=events)

        for block in blocks(models, attempts, schedule, history):
            model = block.model
            controller = controls[model]
            emit(f'Block {block.number} {model} · up to {block.size} attempts')
            for attempt in range(block.start, block.start + block.size):
                policy, arm = controller.plan(history)
                budget = controller.budget
                mode = controller.mode
                optimizing = (adaptive and winner is not None and mode != 'none'
                              and '\nCandidate #' in one_message([winner], 'optimize'))
                if optimizing:
                    policy = ('optimize', 0.2, 'This candidate already passes every test. '
                              'Preserve its selectors, boundaries and ordering. '
                              'Only simplify or speed up equivalent code.')
                    mode = 'one'
                    text = prompt(base, [winner], policy, mode)
                else:
                    text = prompt(base, history, policy, mode)
                if controller.instruction and not optimizing:
                    text += '\n' + controller.instruction
                current = len(history)+1
                switched = bool(history and history[-1]['model'] != model)
                parent = re.search(r'\nCandidate #(\d+):', text)
                event('plan', parent=int(parent[1]) if parent else None, policy=policy[0], memory=mode, limit=budget,
                      instruction=policy[2] if optimizing else controller.instruction, prompt=f'{current}.prompt.txt',
                      block=block.number, switched=switched)
                stem = folder / str(current)
                stem.with_suffix('.prompt.txt').write_text(text)
                emit(f'[{current}/{len(models)*attempts}] {model} {policy[0]} generating '
                     f'(SIM={mode}, output limit={budget})')
                seed = 41 + attempt
                start = monotonic()
                answer, usage = generate(model, text, seed, policy[1], budget)
                code, idea = candidate(answer)
                original = code
                code, fixes = fix_joins(code) if adaptive else (code, [])
                if fixes:
                    stem.with_suffix('.original.txt').write_text(original)
                    emit(f'Preflight · corrected nested join on lines {fixes}')
                key = fingerprint(code)
                evaluation_start = monotonic()
                if usage.get('done_reason') == 'length' and answer.count('```') % 2:
                    rows = 'truncated output'
                else:
                    rows = trial.execute(code, html)
                evaluation_seconds = round(monotonic() - evaluation_start, 5)
                result = evaluate(rows, expected, len(pages), reference, code, key in seen)
                record = dict(id=len(history)+1, model=model, attempt=attempt, policy=policy[0],
                              seed=seed, temperature=policy[1], output_limit=budget, memory=mode,
                              seconds=round(monotonic()-start, 3),
                              sha256=key, idea=idea, **usage, **result)
                stem.with_suffix('.code.txt').write_text(code)
                load = usage.get('load_duration')
                record.update(parent=int(parent[1]) if parent else None,
                              policy_changed=bool(history and history[-1]['policy'] != policy[0]),
                              block=block.number, block_size=block.size, switched=switched,
                              load_seconds=round(load/1e9, 4) if load is not None else None,
                              novel_valid='error' not in result and key not in seen)
                record.update(preflight_lines=fixes, evaluation_seconds=evaluation_seconds)
                apply_runtime(record, history)
                event('parser', preflight_lines=fixes, runtime_penalty=record['runtime_penalty'],
                      candidate=f'{current}.code.txt', reward=result['reward'],
                      exact=result.get('exact_entries'), error=result.get('error'))
                review = controller.review(record)
                record['harness'] = review
                event('harness', **review)
                print(json.dumps(record), file=log)
                if switched:
                    emit(f"Switch to {model} · load {record['load_seconds']}s")
                if review['action'] != 'keep':
                    emit(f"Harness · {review['problem']} x{review['streak']} · {review['action']}")
                status = result.get('error') or f"exact={result['exact_entries']}/{len(expected)} rows={result['returned']}"
                emit(f"[{current}/{len(models)*attempts}] {model} {status} reward={result['reward']:.3f} "
                     f"tokens={usage.get('prompt_eval_count')}+{usage.get('eval_count')} "
                     f"cost={record['runtime_penalty']:.4f} stop={usage.get('done_reason')} {record['seconds']}s")
                record['code'] = code
                if record['passed'] and (winner is None or record['reward'] > winner['reward']):
                    winner = record
                    (folder/'winner.txt').write_text(code)
                    emit(f"Best passing solution · #{current}")
                if not optimizing:
                    arm.append(record)
                history.append(record)
                seen.add(key)
                block.used += 1
                if review['rotate'] and schedule == 'adaptive' and len(models) > 1:
                    emit('Repeated failure · yield block')
                    break
            (folder/f'memory-{len(history)}.txt').write_text(memory(history, 'refine'))
    (folder/'complete').write_text(str(len(history)))


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--book', type=int, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--baseline', type=Path)
    cli.add_argument('--attempts', type=int, default=160)
    args = cli.parse_args()
    if args.attempts < 1:
        cli.error('Positive attempt budget required')
    run(*trial.load_trial(args.book), args.output, args.attempts, args.baseline)
