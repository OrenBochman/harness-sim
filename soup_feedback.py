"""Local, model-specific failure counts and small, auditable prompt interventions."""
from collections import Counter,defaultdict
import diagnosis as fish
import implementation as impl

EXAMPLES = {
    impl.NONE: ('Return rows from extract itself after the final flush.',
                'rows = extract(pages)\nassert isinstance(rows, list)'),
    impl.TAG: ('Emit the enumerate index, never a BeautifulSoup Tag.',
               'assert all(type(i) is int for i,w,d in extract(pages))'),
    impl.METHOD: ('page.index is callable. Use enumerate(pages).',
                  'assert all(type(i) is int for i,w,d in extract(pages))'),
    impl.CHILD: ('Use .contents for indexing. .children is an iterator.',
                 "p = BeautifulSoup('<p>x</p>', 'html.parser').p\nassert iter(p.children) is not None and p.contents[0] == 'x'"),
    impl.SIBLING: ('Use next_siblings or find_next_siblings().',
                   "p = BeautifulSoup('<p>x</p><p>y</p>', 'html.parser').p\nassert p.find_next_sibling('p').text == 'y'"),
    impl.SELECT: ('Pass one CSS selector string to select().',
                  "s = BeautifulSoup('<b>x</b><i>y</i>', 'html.parser')\nassert len(s.select('b, i')) == 2"),
    impl.JOIN: ('Flatten paragraph text before joining.',
                "assert all(isinstance(d,str) for i,w,d in extract(pages))"),
    'invalid tuple format': ('Use (page index, word, definition) triples.',
                            'assert all(type(i) is int and isinstance(w,str) and isinstance(d,str) for i,w,d in extract(pages))'),
    'Expected list': ('Return a concrete list, not a generator.', 'assert isinstance(extract(pages),list)'),
    'NameError': ('Define every output accumulator before the loop.',
                  "assert isinstance(extract([]), list)"),
    'fixture mismatch': ('Preserve the exact ordered rows for the selected regression.',
                         'assert extract(pages) == expected'),
}


class Feedback:
    def __init__(self):
        self.counts = defaultdict(Counter)
        self.turns = Counter()
        self.traces = defaultdict(Counter)
        self.charts = {}

    def observe(self,row):
        c = row['solve']
        model = row['model']
        if 'coder' not in row['policy']:
            return
        self.turns[model]+=1
        faults = {e['defect'] for e in c.get('runtime',[]) if e['defect'] in EXAMPLES}
        for label in faults:
            self.counts[model][label]+=1
            for scope in ('All',model):
                chart=self.charts.setdefault(scope,fish.tree('BeautifulSoup '+scope))
                impl.record(chart,row['id'],model,label,not row.get('error'),'contract')
        nudge = c.get('nudge')
        if nudge:
            group = self.traces[(model,nudge['defect'],nudge['level'])]
            group['sent']+=1
            group['repeated']+=int(nudge['defect'] in faults)
            group['scored']+=int(not row.get('error'))
            group['wins']+=int(c['accepted'])

    def suggest(self,model,available):
        counts = self.counts[model]
        if not counts or available<35:
            return None
        label,n = counts.most_common(1)[0]
        if n<2 and available<320:
            return None
        # Beta(1,1) smoothing. A roomy prompt permits an early example.
        risk=(n+1)/(self.turns[model]+2)
        tip,example=EXAMPLES[label]
        level='example' if available>=140 and (n>=2 or available>=320) else 'label'
        return dict(defect=label,level=level,prior=n,rate=round(risk,4),
                    text=tip+('\n'+example if level=='example' else ''))

    def query(self,model,key):
        chart=self.charts.get(model) or self.charts.get('All')
        if not chart:
            return 'No recorded API errors'
        if key in chart['nodes']:
            key=chart['nodes'][key]['label']
        if key in EXAMPLES:
            return '\n'.join(EXAMPLES[key])
        return fish.mermaid(chart,True)

    def report(self):
        return [dict(model=m,defect=d,level=l,**v) for (m,d,l),v in self.traces.items()]

    def markdown(self):
        parts=['# BeautifulSoup usage by model',
               'Counts show affected proposals and successful reference evaluations after repair.']
        for model,chart in sorted(self.charts.items()):
            parts.extend(['## '+model,'~~~mermaid\n'+fish.mermaid(chart)+'\n~~~'])
            for key,node in chart['nodes'].items():
                if node['label'] in EXAMPLES:
                    parts.append(f"{key} {node['label']} · {node['tries']} affected · {node['gains']} scored")
                    parts.append('~~~python\n'+EXAMPLES[node['label']][1]+'\n~~~')
        return '\n\n'.join(parts)+'\n'
