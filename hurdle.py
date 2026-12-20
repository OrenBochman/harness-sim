"""Prequential forecasts for retained gain. Only scored edits teach effect sizes."""
from collections import Counter, defaultdict
import random


def measured(row):
    return not (row.get('error') or row.get('reject_stage'))


def delta(row):
    if measured(row):
        return round(row['quality'] - row['parent_score'], 8)


def cost(row, executions):
    return dict(seconds=row['seconds'], executions=executions,
                prompt_tokens=row.get('prompt_eval_count') or 0,
                generated_tokens=row.get('eval_count') or 0)


class Hurdle:
    def __init__(self):
        self.groups = defaultdict(Counter)

    @staticmethod
    def keys(role, cause, model, strategy):
        return [(), (role,), (role,cause), (role,cause,model), (role,cause,model,strategy)]

    def observe(self, r):
        change = delta(r)
        stats = Counter(attempts=1, seconds=r['seconds'])
        if change is None:
            stats['rejected'] = 1
        else:
            stats['scored'] = 1
            if change > 0:
                stats.update(wins=1, gain=change)
            elif change < 0:
                stats.update(losses=1, loss=-change)
            else:
                stats['ties'] = 1
        for key in self.keys(r['helper'],r['cause'],r['model'],r['mutation']):
            self.groups[key].update(stats)

    def forecast(self, role, cause, model=None, strategy=None, seed=0):
        # Empirical smoothing. Each narrower cell borrows eight observations
        # from its parent. Empty cells retain the parent's uncertainty.
        q, win, loss, up, down, seconds = .5, 1/3, 1/3, .02, .02, 10.
        qa = qb = wa = 1.
        wb = 2.
        depth = 0
        for i,key in enumerate(self.keys(role,cause,model,strategy)):
            g = self.groups.get(key)
            if not g:
                break
            depth = i
            weight = 8 if i else 2
            qa, qb = g['scored']+weight*q, g['rejected']+weight*(1-q)
            q = qa/(qa+qb)
            seconds = (g['seconds']+weight*seconds)/(g['attempts']+weight)
            if g['scored']:
                weight = 8 if i else 3
                wa, wb = g['wins']+weight*win, g['scored']-g['wins']+weight*(1-win)
                win = wa/(wa+wb)
                loss = (g['losses']+weight*loss)/(g['scored']+weight)
                up = (g['gain']+weight*up)/(g['wins']+weight)
                down = (g['loss']+weight*down)/(g['losses']+weight)
        rng = random.Random(seed)
        samples = sorted(rng.betavariate(qa,qb)*rng.betavariate(wa,wb)
                         for _ in range(128))
        return dict(q=q,p_gain=win,p_tie=1-win-loss,p_loss=loss,
                    mean_gain=up,mean_loss=down,signed_if_scored=win*up-loss*down,
                    retained=q*win*up, seconds=seconds,depth=depth,
                    pessimistic_per_second=samples[12]*up/seconds)


def report(rows):
    """Walk forward, predicting each edit before observing its result."""
    learner = Hurdle()
    errors = Counter()
    costs = Counter()
    for r in rows:
        if not r.get('learning') or not r.get('helper'):
            continue
        stats = learner.groups[()]
        forecast = learner.forecast(r['helper'],r['cause'],r['model'],r['mutation'],r['id'])
        if stats['attempts']>=100:
            actual = int(measured(r))
            errors['n'] += 1
            errors['q'] += (actual-forecast['q'])**2
            errors['base_q'] += (actual-(stats['scored']+1)/(stats['attempts']+2))**2
            if actual:
                win = int(delta(r)>0)
                errors['m'] += 1
                errors['win'] += (win-forecast['p_gain'])**2
                errors['base_win'] += (win-(stats['wins']+1)/(stats['scored']+3))**2
        learner.observe(r)
        if 'cost' in r:
            costs.update(r['cost'])
            costs['metered'] += 1
    stats = learner.groups[()]
    print(f"{stats['attempts']} attempts · {stats['rejected']} rejected · {stats['scored']} scored")
    print(f"{stats['wins']} gains · {stats['ties']} ties · {stats['losses']} losses · "
          f"retained {stats['gain']:.6f} · {stats['seconds']:.1f}s")
    for label,key,n in [('P(scored)','q','n'),('P(gain | scored)','win','m')]:
        if errors[n]:
            print(f"{label} · n={errors[n]} · Brier {errors[key]/errors[n]:.6f} · "
                  f"pooled {errors['base_'+key]/errors[n]:.6f}")
    if costs:
        print(f"Metered attempts {costs['metered']} · {costs['executions']} executions · "
              f"{costs['prompt_tokens']} input / {costs['generated_tokens']} generated tokens")
    return stats
