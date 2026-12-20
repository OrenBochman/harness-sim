"""On-demand local calibration. Stored examples contain no study material."""
from collections import Counter, defaultdict
import json
from time import monotonic

from meta_memory import read

PROBES = [
    ("Return the tag name that selects table rows, without brackets.", "tr"),
    ("A definition contains 'see <strong>elm</strong> below'. Only leading bold labels "
     "start entries. Return 'split' or 'continue'.", "continue"),
    ("Expected keys are A,A,B. Output keys are A,B,B,B. Match occurrences once. "
     "Return the number of extra occurrences as digits.", "2"),
]


class Calibration:
    def __init__(self,folder):
        self.path=folder/'model-warmup.json'
        self.samples=json.loads(read(self.path) or '{}')
        self.history=defaultdict(Counter)
        self.total=Counter()
        self.switches=defaultdict(list)
        self.previous=None

    def run(self,model,generate,save,report,stop):
        rows=self.samples.setdefault(model,[])
        form=dict(type='object',properties=dict(answer=dict(type='string')),
                  required=['answer'],additionalProperties=False)
        for i in range(len(rows),len(PROBES)):
            if stop():
                raise KeyboardInterrupt
            question,expected=PROBES[i]
            report(f'Warmup · {model} · {i+1}/{len(PROBES)}')
            start=monotonic()
            answer,usage=generate(model,'Answer briefly in JSON. '+question,87010+i,0.,64,schema=form)
            try:
                ok=str(json.loads(answer)['answer']).strip().lower()==expected
            except (ValueError,KeyError,TypeError):
                ok=False
            rows.append(dict(ok=ok,seconds=round(monotonic()-start,4),
                             load=(usage.get('load_duration') or 0)/1e9,
                             input=usage.get('prompt_eval_count') or 0,
                             output=usage.get('eval_count') or 0))
            save(self.path,self.samples)
            report(f"Warmup · {'pass' if ok else 'miss'} · {rows[-1]['seconds']}s · load {rows[-1]['load']:.2f}s")

    def observe(self,r):
        if not r.get('calls') or r['solve'].get('replay_of'):
            return
        m=r['model']
        probe=r['solve'].get('warmup_cost',{})
        load=max(0,r.get('load_seconds',0)-probe.get('load',0))
        if self.previous and m!=self.previous:
            self.switches[self.previous,m].append(load+probe.get('load',0))
        self.previous=m
        values=dict(n=1,wins=int(r['solve']['exact_gain']>0),
                    input=max(0,r.get('prompt_eval_count',0)-probe.get('input',0)),
                    output=max(0,r.get('eval_count',0)-probe.get('output',0)),
                    work=max(0,r['seconds']-probe.get('seconds',0)-load))
        self.history[m].update(values)
        self.total.update(values)

    def cost(self,m):
        return {k:sum(row[k] for row in self.samples.get(m,[])) for k in ('input','output','load','seconds')}

    def forecast(self,m):
        rows=self.samples.get(m,[])
        c=self.history[m]
        others=self.total-c
        # Shrink toward other models. A perfect probe score can only raise
        # the prior odds modestly. Probes never become repair wins.
        rate=(1+others['wins'])/(20+others['n'])
        passed=sum(r['ok'] for r in rows)
        factor=1+(passed-len(rows)/2)/(len(rows)+2)
        prior=min(.99,rate*factor)
        def estimate(k):
            if not self.total['n']:
                return None
            typical=others[k]/others['n'] if others['n'] else c[k]/max(1,c['n'])
            return round((3*typical+c[k])/(3+c['n']),2)
        pair=self.switches.get((self.previous,m),[])
        loads=pair or [x for (_,dest),xs in self.switches.items() if dest==m for x in xs]
        if not loads and rows:
            loads=[rows[0]['load']]
        return dict(model=m,attempts=c['n'],wins=c['wins'],probability=(8*prior+c['wins'])/(8+c['n']),
                    seconds=estimate('work'),input=estimate('input'),output=estimate('output'),
                    switch=round(sum(loads)/len(loads),3) if loads else None,
                    source=self.previous,pair_samples=len(pair),probes=len(rows),passed=passed,
                    warmup=self.cost(m))
