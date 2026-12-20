"""Sample-to-book forecasts for edits. Only measured book outcomes update them."""
from collections import Counter, defaultdict

import function_edits as edits
import learning

METRICS = ('exact','recall','definition_f1','precision')


def values(row):
    return dict(exact=row['exact_entries']/row['expected'],
                recall=row['recall'],definition_f1=row['definition_f1'],precision=row['precision'])


def difference(old, new):
    return {k:round(new[k]-old[k],10) for k in METRICS}


def dominates(a,b):
    return all(a[k]>=b[k] for k in METRICS) and a['risk']<=b['risk'] and (
        a['risk']<b['risk'] or any(a[k]>b[k] for k in METRICS))


def frontier(pool):
    """Remove dominated candidates. Prioritize exact recovery, then low risk.
    Preserve the DPP weights to resolve remaining ties.
    """
    keep = [(x,w) for x,w in pool if not any(
        dominates(y['forecast'],x['forecast']) for y,_ in pool)]
    def priority(pair):
        v = pair[0]['forecast']
        return v['exact'],-v['risk'],v['recall'],v['definition_f1'],v['precision']
    best = max(map(priority,keep))
    return [p for p in keep if priority(p)==best],len(keep)


class Value:
    """Learn signed book deltas and probability of any component loss by
    helper and sample change direction. Shrink sparse averages toward sample evidence.
    """
    def __init__(self):
        self.cells = defaultdict(Counter)

    @staticmethod
    def key(role, sample):
        return role,tuple((sample[k]>0)-(sample[k]<0) for k in METRICS)

    def predict(self,role,sample):
        cell = self.cells.get(self.key(role,sample),Counter())
        n = cell['n']
        v = {k:(cell[k]+2*sample[k])/(n+2) for k in METRICS}
        v.update(risk=(cell['losses']+1)/(n+2),observations=n)
        return v

    def observe(self,role,obj):
        if not obj or 'actual' not in obj:
            return
        cell = self.cells[self.key(role,obj['sample'])]
        cell.update(obj['actual'])
        cell.update(n=1,losses=int(min(obj['actual'].values())<0))

    def outcome(self,role,before,after,parent,result):
        if any('error' in r or 'definition_f1' not in r for r in (before,after,parent,result)):
            return None
        sample = difference(values(before),values(after))
        actual = difference(values(parent),values(result))
        return dict(sample=sample,predicted=self.predict(role,sample),actual=actual,
                    pairs=result['exact_entries']-parent['exact_entries'],
                    pareto=min(actual.values())>=0 and max(actual.values())>0,
                    regression=min(actual.values())<0)


class Boundary:
    """One attempt, one fixed incumbent. Cache only aggregate sample results."""
    def __init__(self,task,role,before,value):
        self.task,self.role,self.before,self.value = task,role,before,value
        self.cache = {}

    def check(self,parts,info):
        key = learning.key(parts)
        if key not in self.cache:
            error,after = edits.reject(parts,self.role,self.task,self.before,screened=True)
            forecast = None
            if not error and 'error' not in self.before:
                diff = difference(values(self.before),values(after))
                forecast = self.value.predict(self.role,diff)
            self.cache[key] = error,after,forecast
            info.setdefault('boundary_checks',[]).append(dict(error=error,forecast=forecast))
        return self.cache[key]
