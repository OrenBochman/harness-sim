"""Reconstruct the online helper predictor without changing the running study."""
from collections import Counter
import math

import learning
from meta_memory import read
from parser_tokens import helper


def components(row):
    if not row or row.get('error') or row.get('reject_stage'):
        return None
    keys = ('precision','recall','definition_f1','exact_f1')
    if any(row.get(k) is None for k in keys):
        return None
    return [row[k] for k in keys]+[int(bool(row.get('passed')))]


def group(key):
    if key.startswith('name/'):
        return 'Names'
    if key.startswith('literal/'):
        return 'Literals'
    if key.startswith('.'):
        return 'Attributes'
    return 'Parent → child' if '>' in key else 'Syntax nodes'


class Replay:
    def __init__(self):
        self.model = learning.Linear()
        self.edits = {}

    def observe(self,r):
        x = r.get('edit_features')
        if not x or 'value_target' not in r:
            return None
        before = self.model.predict(x)
        weights = {k:self.model.weights[k] for k in x}
        target = r['value_target']
        self.model.update(x,target)
        self.edits[r['id']] = x,weights
        return dict(predicted=before, target=target, after=self.model.predict(x),
                    credit=r.get('credit'), parent=r.get('parent_score'))

    def detail(self,folder,metrics,baselines,number):
        if not self.edits:
            return None
        if number not in self.edits:
            number = next((i for i in reversed(self.edits) if metrics[i].get('passed')),
                          next(reversed(self.edits)))
        r = metrics[number]
        parent = metrics.get(r.get('base_id')) if r.get('base_id') else baselines.get(r['book'])
        x,w = self.edits[number]
        result = dict(id=number,current=self.model.predict(x),parts=components(r),
                      base=components(parent),groups={},lines=[],features=[])
        # Show only the canonical generated helper whose vector matches the log.
        if not isinstance(number,int) or r['helper'] not in learning.ROLES:
            return result
        code = helper(read(folder/f'{number}.code.txt'),r['helper'])
        if not code:
            return result
        hits = list(learning.feature_occurrences(code))
        counts = Counter(k for _,k in hits)
        actual = learning.vector(counts)
        if actual.keys()!=x.keys() or any(not math.isclose(actual[k],x[k]) for k in x):
            return result
        lines = [[text,0.,0.] for text in code.splitlines()]
        for key,v in x.items():
            a,b = w[key]*v,self.model.weights[key]*v
            pair = result['groups'].setdefault(group(key),[0.,0.])
            pair[0] += a
            pair[1] += b
            result['features'].append([key,a,b])
        for line,key in hits:
            share = x[key]/counts[key]
            lines[line-1][1] += w[key]*share
            lines[line-1][2] += self.model.weights[key]*share
        result['lines'] = lines
        return result
