"""Compare completed SIM runs with the earlier bandit using common metrics."""
import argparse
from collections import Counter
import json
from pathlib import Path
from experiment_journal import iter_records


def summarize(rows):
    def peak(field):
        return max(r.get(field, 0) for r in rows)

    def f1(r):
        return 2*r.get('exact_entries', 0) / (r.get('returned', 0)+r.get('expected', 1))

    wins = [r for r in rows if r['passed']]
    best = max(rows, key=lambda r: r.get('legacy_reward', r['reward']))
    return dict(attempts=len(rows), unique=len({r['sha256'] for r in rows}),
                passes=len(wins), first_pass=wins[0]['attempt'] if wins else None,
                shortest_pass_bytes=min((r.get('compressed_bytes') for r in wins), default=None),
                max_page_word=peak('correct_page_and_word'), max_exact=peak('exact_entries'),
                max_exact_f1=max(map(f1, rows)), max_definition_f1=peak('definition_f1')
                if 'definition_f1' in rows[0] else None,
                best_by_legacy={k:best.get(k) for k in
                                ('attempt','returned','correct_page_and_word','exact_entries')},
                legacy_reward=best.get('legacy_reward', best['reward']),
                best_reward=peak('reward'), errors=Counter(r['error'] for r in rows if 'error' in r),
                input_tokens=sum(r.get('prompt_eval_count') or 0 for r in rows),
                output_tokens=sum(r.get('eval_count') or 0 for r in rows),
                seconds=round(sum(r['seconds'] for r in rows), 2))


def read(folder):
    return list(iter_records(folder/'scores.jsonl'))


def compare(folder, baseline):
    count = int((folder/'complete').read_text())
    rows = read(folder)
    if len(rows) != count or (folder/'initial.txt').read_bytes() != (baseline/'initial.txt').read_bytes():
        raise ValueError('Incomplete trial or incompatible diagnostics')
    results = {'baseline': summarize(read(baseline))}
    origins = {}
    transferred = Counter()
    for r in rows:
        models = origins.setdefault(r['sha256'], set())
        if models - {r['model']}:
            transferred[r['model']] += 1
        models.add(r['model'])
    for model in dict.fromkeys(r['model'] for r in rows):
        group = [r for r in rows if r['model'] == model]
        results[model] = dict(**summarize(group), first16=summarize(group[:16]),
                              from_previous_model=transferred[model],
                              policies=Counter(r['policy'] for r in group))
    return results


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('baseline', type=Path)
    args = cli.parse_args()
    print(json.dumps(compare(args.folder, args.baseline), indent=2))
