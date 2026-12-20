"""Small persistent investigation trees, independent of parsers and model clients."""
import random
import re

SEEDS = {
    'coverage': ['Entry containers skipped', 'Page filter excludes entries', 'Inline label missed'],
    'definitions': ['Label leaks into definition', 'Paragraph breaks lost', 'Continuation grouped incorrectly'],
    'extras': ['Navigation accepted', 'Duplicate entry emitted', 'Continuation treated as label'],
    'order': ['Page order changed', 'Repeated senses reordered'],
    'harness': [],
}


def clean(text):
    return ' '.join(re.sub('[^a-zA-Z0-9 ._-]', ' ', str(text)).split())[:88]


def tree(issue):
    result = dict(issue=issue, nodes={}, active=None, resolved=False)
    for label in SEEDS.get(issue,[]):
        add(result,label)
    return result


def add(chart,label,parent=None):
    label = clean(label)
    if len(label)<4 or re.search(r'hypothesis (is )?missing|missing hypothesis|no hypothesis',label,re.I):
        return None
    for key,node in chart['nodes'].items():
        if node['label'].lower()==label.lower():
            return key
    if parent not in chart['nodes']:
        parent = None
    key = 'H'+str(len(chart['nodes'])+1)
    chart['nodes'][key] = dict(label=label,parent=parent,tries=0,gains=0,closed=False)
    chart['resolved'] = False
    return key


def chances(chart):
    """Normalized smoothed repair yields, not posterior probabilities of root cause."""
    nodes = chart['nodes']
    parents = {v['parent'] for v in nodes.values() if not v['closed']}
    w = {k:(v['gains']+1)/(v['tries']+2) for k,v in nodes.items()
         if k not in parents and not v['closed']}
    return {k:v/sum(w.values()) for k,v in w.items()}


def pick(chart,rng=None):
    rng = rng or random
    p = chances(chart)
    return rng.choices(list(p),weights=list(p.values()))[0] if p else None


def mermaid(chart,compact=False):
    p = chances(chart)
    nodes = chart['nodes']
    keys = set(nodes)
    if compact:
        keys = set(sorted(p,key=p.get,reverse=True)[:5])
        if chart['active']:
            keys.add(chart['active'])
        for k in list(keys):
            while nodes[k]['parent']:
                k = nodes[k]['parent']
                keys.add(k)
    lines = ['ishikawa-beta','  '+clean(chart['issue'])]
    ordered = []
    pending = [None]
    while pending:
        parent = pending.pop()
        if parent:
            ordered.append(parent)
        pending.extend(reversed([k for k,v in nodes.items() if v['parent']==parent]))
    for key in ordered:
        node = nodes[key]
        if key not in keys:
            continue
        parent,depth = node['parent'],2
        while parent:
            depth += 1
            parent = nodes[parent]['parent']
        marker = ' ACTIVE' if key==chart['active'] else ''
        suffix = f" {node['gains']}/{node['tries']}" + (' done' if node['closed'] else '')
        lines.append('  '*depth+key+marker+' '+node['label']+suffix)
    return '\n'.join(lines)


def track(chart,key,attempt,improved,report):
    node = chart['nodes'][key]
    node['tries'] += 1
    node['gains'] += int(improved)
    node.update(last=attempt,report=report[:300])
    chart['active'] = key


def coverage(chart):
    leaves = chances(chart)
    return sum(chart['nodes'][k]['tries']>0 for k in leaves),len(leaves)


def growth_ready(chart):
    tested,total = coverage(chart)
    return not total or tested*2>total


def explore(chart,rng):
    fresh = [k for k in chances(chart) if not chart['nodes'][k]['tries']]
    return rng.choice(fresh) if fresh and not growth_ready(chart) else pick(chart,rng)


# Operator to hypothesis mapping. Preserve a seed's descendants when agents
# refine it, and give explicit new hypotheses a chance to match by label.
def hypothesis(item):
    family,name=item['family'],item['name']
    if family=='filter':
        return 'Duplicate entry emitted' if name in ('repeat','deduplicate') else 'Empty definition accepted'
    if family=='coverage':
        return 'Page filter excludes entries' if item['helper']=='accept_page' else 'Entry containers skipped'
    if family=='text':
        return 'Label leaks into definition' if 'label' in name else 'Paragraph breaks lost' if 'paragraph' in name else 'Definition spacing or punctuation'
    return {'order':'Page order changed','boundary':'Continuation treated as label',
            'label':'Inline label missed','continuation':'Continuation grouped incorrectly',
            'layout':'Entry containers skipped'}[family]


def eligible(chart,item):
    label=hypothesis(item)
    nodes=chart['nodes']
    active=chances(chart)
    words=lambda s:set(re.findall('[a-z]+',s.lower()))-{'the','and','or','as','a','in','is','of','to'}
    tags=words(label+' '+item['name']+' '+item['family'])
    scores={}
    for k in active:
        parent=k
        while parent and nodes[parent]['label']!=label:
            parent=nodes[parent]['parent']
        overlap=len(tags & words(nodes[k]['label']))
        if parent or overlap>=2:
            scores[k]=overlap+2*bool(parent)
    if not scores:
        if any(v['label']==label for v in nodes.values()):
            return []  # Respect closed hypotheses.
        return [add(chart,label)]
    return [k for k,v in scores.items() if v==max(scores.values())]


def route(chart,pool,rng):
    groups={}
    for item in pool:
        for k in eligible(chart,item):
            groups.setdefault(k,[]).append(item)
    if not groups:
        return None
    # Sample from available hypotheses only. Cap the influence of a noisy
    # screen at two pseudo-observations. Reserve 10% for uniform exploration.
    weights={}
    for k,items in groups.items():
        v=chart['nodes'][k]
        screen=(1+v.get('useful',0))/(2+v.get('screens',0))
        mean=(v['gains']+2*screen)/(v['tries']+2)
        weights[k]=mean*max(1,max(x['evidence'] for x in items))
    total=sum(weights.values())
    probs={k:.9*w/total+.1/len(weights) for k,w in weights.items()}
    leaf=rng.choices(list(probs),weights=list(probs.values()))[0]
    trace=dict(leaf=leaf,issue=chart['issue'],probability=probs[leaf],eligible=probs)
    return trace,groups[leaf]
