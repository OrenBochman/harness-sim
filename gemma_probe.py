"""Replay saved length failures without private inputs or generated-code execution."""
import argparse
import ast
import json
from pathlib import Path
from time import monotonic
import sim_trial as sim


def replay(source, target, attempts, controls=False):
    history = []
    base = (source/'initial.txt').read_text()
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (target/'scores.jsonl').open('x', buffering=1) as log:
        for line in (source/'scores.jsonl').read_text().splitlines():
            row = json.loads(line)
            n = row['id']
            if row['model'] == 'gemma4:e4b' and row['attempt'] in attempts:
                policy = next(p for p in sim.POLICIES if p[0] == row['policy'])
                original = (source/f'{n}.prompt.txt').read_text()
                single = sim.prompt(base, history, policy, 'one')
                variants = [('original', original), ('one', single)]
                if controls:
                    old = original.rindex(policy[2])
                    new = single.rindex(policy[2])
                    variants = [('style-only', original[:old]+single[new:]),
                                ('memory-only', single[:new]+original[old:])]
                for mode, text in variants:
                    start = monotonic()
                    answer, usage = sim.generate(row['model'], text, row['seed'], row['temperature'], 1024)
                    code, _ = sim.candidate(answer)
                    try:
                        ok = any(isinstance(f, ast.FunctionDef) and f.name == 'extract'
                                 for f in ast.parse(code).body)
                    except (SyntaxError, RecursionError, ValueError):
                        ok = False
                    (target/f'{n}-{mode}.code.txt').write_text(code)
                    record = dict(model=row['model'], attempt=row['attempt'], policy=mode,
                                  original_stop=row['done_reason'], valid_function=ok,
                                  seconds=round(monotonic()-start, 2), **usage)
                    print(json.dumps(record), file=log)
                    print(mode, row['attempt'], usage['eval_count'], usage['done_reason'], ok, flush=True)
            row['code'] = (source/f'{n}.code.txt').read_text()
            history.append(row)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source', type=Path)
    cli.add_argument('target', type=Path)
    cli.add_argument('attempts', nargs='+', type=int)
    cli.add_argument('--controls', action='store_true')
    args = cli.parse_args()
    replay(args.source, args.target, args.attempts, args.controls)
