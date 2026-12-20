"""Bounded skill retrieval and session-local evidence. No model-selected file paths."""
from pathlib import Path
import json
import re
from time import monotonic

import diagnosis as fish
from meta_memory import bm25, terms

SKILLS = ('planning','sim_search','fishbone','test_query','beautifulsoup','harness_solving')
GUIDES = {k:(Path(__file__).parent/'skills'/k.replace('_','-')/'SKILL.md').read_text().split('---',2)[2].strip() for k in SKILLS}


def units(text):
    return (len(text.encode())+2)//3


class Session:
    """Charge optional evidence once. Repeated prompt use is separately metered by Ollama."""
    def __init__(self, allowance):
        self.allowance = self.left = allowance
        self.history = []
        self.active = {}

    def edit(self,drop):
        for k in re.findall(r'E\d+',drop.upper()):
            self.active.pop(k,None)

    def request(self,name,arg,dispatch,retain=True):
        start = monotonic()
        key = 'E'+str(len(self.history)+1)
        fee = 40 if name=='css' else 10
        if self.left<fee+10:
            return None
        value = GUIDES.get(arg.strip(),'Unknown skill') if name=='skill' else dispatch(name,arg)
        text = value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
        cap = min(1400 if name=='dom' else 1800,3*(self.left-fee))
        if len(text.encode())>cap:
            text = text.encode()[:max(0,cap-3)].decode(errors='ignore')+'...'
        cost = fee+units(text)
        self.left -= cost
        item = dict(id=key,role="planner" if retain else "harness",tool=name,argument=arg,result=text,cost=cost,
                    ms=round(1000*(monotonic()-start),2))
        self.history.append(item)
        if retain:
            self.active[key] = item
        return text

    def render(self,limit=2700,for_code=False):
        parts = []
        for k,v in reversed(self.active.items()):
            if for_code and v['tool']=='skill':
                continue
            line = f"{k} {v['tool']} {v['argument']} = {v['result']}"
            if len(line.encode())+1<=limit:
                parts.append(line)
                limit -= len(line.encode())+1
        return '\n'.join(reversed(parts))


def sample(chart,root,rng):
    weights = fish.chances(chart)
    def under(k):
        while k:
            if k==root:
                return True
            k = chart['nodes'][k]['parent']
        return False
    pool = [k for k in weights if not root or under(k)]
    if not pool:
        return {'error':'No open leaf in subtree'}
    key = rng.choices(pool,weights=[weights[k] for k in pool])[0]
    return dict(leaf=key,label=chart['nodes'][key]['label'],
                probability=round(weights[key]/sum(weights[k] for k in pool),4))


class Archive:
    """Rebuild searchable SIM projections from committed turns only."""
    def __init__(self):
        self.cards = []
        self.cases = []

    def observe(self,r):
        c,review = r.get('solve') or {},r.get('review') or {}
        if not isinstance(review,dict):
            review = {}
        n,i = r['book'],r['id']
        title = c.get('title',f"B{n}/"+str(r.get('cause') or r.get('helper') or 'trial'))
        won = c.get('accepted',bool(r.get('passed') or r.get('improvement',0)>0))
        value = max(0,r.get('improvement',0),r.get('credit',0))
        def add(role,text,help_for='',success=won):
            if not text:
                return
            text = str(text)[:450]
            self.cards.append(dict(id=i,book=n,agent=r.get('model',''),title=title,
                role=role,help=help_for,success=success,value=value if success else 0,
                text=text,words=terms(title+' '+text)))
        lab=(c.get('investigation') or {}).get('continuation')
        if lab:
            outcomes=', '.join(f"{t['name']} +{t.get('new',0)} -{t.get('lost',0)}" for t in lab['trials'] if 'new' in t)
            add('harness',lab.get('defect','Continuation')+' screen. '+(outcomes or 'No supported mutation found.')+
                ' Confirm against full reference.','coder')
        if c.get('nudge'):
            note = c['nudge']
            add('harness',f"Reminder {note['level']} {note['defect']} repeated={note['repeated']} scored={note['scored']}",'coder')
        add('coder',c.get('report') or review.get('hypothesis') or r.get('idea'))
        add('coder',review.get('fix') or review.get('coder'),'coder')
        for msg in dict.fromkeys([review.get('complaint'),review.get('harness'),c.get('plan',{}).get('complaint')]):
            if msg and msg.lower() not in ('none','n/a','no'):
                add('coder',msg,'harness')
        for node in c.get('harness',{}).get('nodes',{}).values():
            if node.get('last')==i:
                add('harness',node['label']+' '+node['report'],success=node['closed'])
        for case in c.get('tests',[]):
            self.cases.append(dict(id=i,title=title,report=c['report'][:210],**{
                k:case[k] for k in ('before','after','pages','expected')}))

    def tests(self,arg,book,issue,leaf):
        target,_,run = arg.partition('#')
        target = target.strip() or leaf
        if re.fullmatch(r'H\d+',target):
            target = issue+'/'+target
        if not re.match(r'B\d+/',target):
            target = f'B{book}/'+target
        return [c for c in reversed(self.cases)
                if (c['title']==target or c['title'].startswith(target+'/'))
                and (not run or str(c['id'])==run.strip())][:2]

    def search(self,arg,book,issue,leaf,model,turn):
        f = dict(re.findall(r'(\w+)=([^ ]+)',arg))
        query = re.sub(r'\w+=[^ ]+','',arg).strip()
        agent = f.get('agent','')
        recent = f.get('recent','')
        scope = f.get('book',str(book))
        pool = []
        for c in self.cards:
            parts = c['title'].split('/')
            if scope!='all' and str(c['book'])!=scope.lstrip('B'):
                continue
            if recent.isdecimal() and turn-c['id']>int(recent):
                continue
            if agent and not (c['agent']==model if agent=='me' else
                              c['agent']!=model if agent=='others' else agent==c['agent']):
                continue
            fields = dict(issue=parts[1],leaf=parts[-1],role=c['role'],help=c['help'],
                          outcome='success' if c['success'] else 'failure')
            if all(f.get(k,v)==v for k,v in fields.items()):
                pool.append(c)
        scores = bm25(query or f.get('issue',issue),[c['words'] for c in pool])
        def rank(pair):
            c,similarity = pair
            return (similarity/(1+similarity)+.5*(c['title']==f'B{book}/{issue}/{leaf}')
                    +.3*c['success']+min(.6,10*c['value'])+.25/(1+(turn-c['id'])/30))
        result,seen = [],set()
        for c,_ in sorted(zip(pool,scores),key=rank,reverse=True):
            if c['text'] in seen:
                continue
            seen.add(c['text'])
            result.append(f"#{c['id']} {c['title']} {c['agent']} {c['role']} "
                          f"{'gain' if c['success'] else 'no gain'} {c['help']} {c['text'][:185]}")
            if len(result)==3:
                break
        return '\n'.join(result)

    def advice(self,arg,book,issue,leaf,model,turn):
        """Keep strict search available. Label any change of scope to the planner."""
        query=arg.strip()
        filters=dict(re.findall(r'(\w+)=([^ ]+)',query))
        # Treat a foreign issue plus leaf without an explicit book as a stale branch.
        # Explicit book=... still permits deliberate transfer.
        stale='book' not in filters and 'leaf' in filters and filters.get('issue',issue)!=issue
        if query and not stale:
            exact=self.search(query,book,issue,leaf,model,turn)
            if exact:
                return exact
        local=f'issue={issue} leaf={leaf}'
        for filters in (local,f'issue={issue}',''):
            result=self.search(filters,book,issue,leaf,model,turn)
            if result:
                label='Fallback' if query else 'Active search'
                return f'{label} B{book} {filters or "book only"}\n'+result
        return f'No SIM for B{book}. Probe the current layout instead.'
