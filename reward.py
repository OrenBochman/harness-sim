"""Score paired runs. Never trade a lower pass count for lower cost."""
from math import isfinite
from statistics import mean, median

MARGIN = 0.005


def reward(passed, tokens, ms):
    if not passed:
        return 0.0
    return 0.80 + 0.10 / (1 + tokens / 100) + 0.10 / (1 + ms / 1000)


def summarize(rows):
    """Use the same scoring rule for both arms, even with missing usage."""
    if len(rows) != 2 or len(rows[0]) != len(rows[1]) or not rows[0]:
        raise ValueError('Expected paired trials')
    measured = all(r.get('tokens') is not None and r.get('wall_ms') is not None
                   for arm in rows for r in arm)
    result = {'n': len(rows[0]), 'measured': measured}
    for name, arm in zip(('plain', 'edited'), rows):
        correct = sum(r['passed'] for r in arm)
        score = correct / len(arm)
        if measured:
            score = mean(reward(r['passed'], r['tokens'], r['wall_ms']) for r in arm)
        result[name] = dict(correct=correct, reward=score,
                            mean_tokens=mean(r['tokens'] for r in arm) if measured else None,
                            median_ms=median(r['wall_ms'] for r in arm) if measured else None)
    return result


def decision(summary):
    plain, edited = summary['plain'], summary['edited']
    n = summary['n']
    if type(n) is not int or n < 1:
        raise ValueError('Invalid trial count')
    for arm in (plain, edited):
        correct, score = arm['correct'], arm['reward']
        if (type(correct) is not int or not 0 <= correct <= n
                or type(score) not in (int, float) or not isfinite(score)
                or not 0.8 * correct / n - 1e-12 <= score <= correct / n + 1e-12):
            raise ValueError('Invalid reward summary')
    if plain['correct'] != edited['correct']:
        return edited['correct'] > plain['correct']
    return edited['correct'] > 0 and edited['reward'] - plain['reward'] > MARGIN
