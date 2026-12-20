"""Focused investigations. No book strings or worker outputs in public evidence."""
import ast
from collections import Counter
from hashlib import sha256
import json
import re

import function_edits
import implementation
import parser_trial
import sim_trial
import structural


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=True).encode()).hexdigest()


def priority(row):
    if not row or not row.get('expected'):
        return (float('inf'),)
    c=row.get('checks',{})
    gap=row['expected']-row['exact_entries']
    extras=c.get('extra',max(0,row['returned']-row['expected']))
    return (gap+extras,not c.get('order_ok'),extras,not bool(c),gap/row['expected'])


class Investigation:
    def __init__(self,config):
        self.policy=config.get('focus','rotate')
        self.enabled=self.policy!='rotate'
        self.id=config.get('focus_id')
        self.book=None
        self.seconds=0
        self.measured=0
        self.stale=0
        self.branch=0
        self.cycle=1
        self.failures=Counter()
        self.rejects=set()
        self.behaviors=set()
        self.last=[]
        self.reason=''
        self.stop=''

    def observe(self,r):
        card=r.get('solve') or {}
        state=card.get('investigation') or {}
        if state.get('cache_reject'):
            self.rejects.add(state['cache_reject'])
        if not self.enabled or not state or state['id']!=self.id:
            return
        self.book=r['book']
        self.reason=state['reason']
        self.seconds+=r['seconds']
        self.measured+=int(not r.get('error'))
        self.stale=0 if card['accepted'] else self.stale+1
        if card['accepted']:
            self.branch=0
        else:
            self.failures[state['decision'][:60]]+=1
        if state.get('behavior'):
            self.behaviors.add(state['behavior'])
        self.last=(self.last+[state['decision']])[-3:]
        if r['passed']:
            self.stop='Solved'
        elif self.policy!='pin' and (self.measured>=12 or self.seconds>=1800):
            self.stop='Investigation budget reached'
        elif self.stale>=3:
            self.stale=0
            self.branch+=1
            if self.branch>=max(1,state.get('target_count',1)):
                self.branch=0
                self.cycle+=1
                self.reason=f'helper cycle {self.cycle} · revisit remaining hypotheses'
            else:
                self.reason='previous helper exhausted three tries, switching helper on the same book'

    def select(self,pending,best,focus):
        if self.stop:
            return
        if self.book is None:
            if self.policy=='pin':
                self.book=focus
                self.reason='explicit pin'
            elif pending:
                self.book=min(pending,key=lambda n:(priority(best.get(n)),n))
                self.reason='fewest missing exact rows plus extras, then stable order'
        if self.book not in pending:
            self.stop='Selected book solved or unavailable'
            return
        return self.book

    def status(self):
        return dict(policy=self.policy,book=self.book,reason=self.reason,seconds=round(self.seconds,1),
                    measured=self.measured,stale=self.stale,last=self.last,stop=self.stop,
                    failures=dict(self.failures),branch=self.branch,cycle=self.cycle)


def signature(expected,actual):
    """Describe a difference with counts and punctuation categories only."""
    left=0
    while left<min(len(expected),len(actual)) and expected[left]==actual[left]:
        left+=1
    right=0
    while right<min(len(expected),len(actual))-left and expected[-1-right]==actual[-1-right]:
        right+=1
    def fragment(text):
        middle=text[left:len(text)-right]
        marks=''.join(c for c in middle if c in '.,;:!?()[]-–—/ ' or c=='\n')
        # Reveal formatting conventions without returning letters or words.
        hidden=Counter(f'U+{ord(c):04X}' for c in middle if c in '\u00ad\u00a0\u200b\ufeff\u2028\u2029')
        if hidden:
            marks=','.join(hidden)+marks
        return [len(middle),len(middle.split()),marks[:10]]
    return dict(prefix=left,suffix=right,needed=fragment(expected),remove=fragment(actual),
                whitespace=expected.split()==actual.split(),paragraphs=[expected.count('\n\n'),actual.count('\n\n')])


def site(page,word):
    for tag in page.find_all(['b','span','a','strong','dt','h1','h2','h3','p']):
        if structural.plain(tag.get_text())==word:
            path=[x.name if x.name in structural.TAGS else 'other' for x in [tag,*tag.parents][:4]]
            block=tag.find_parent(['p','li','dt']) or tag
            after=block.find_next_sibling()
            return dict(path='/'.join(reversed(path)),children=len(block.find_all(True,recursive=False)),
                        following=after.name if after and after.name in structural.TAGS else '-')
    return dict(path='unlocated')


def delta(before,after,expected):
    ref=Counter(expected)
    a=Counter(map(tuple,before)) & ref
    b=Counter(map(tuple,after)) & ref
    return dict(new=(b-a).total(),lost=(a-b).total(),retained=(a&b).total())


def patch(source,target,answer):
    """One helper, unchanged signature, no replacement driver or extra declarations."""
    answer=re.sub(r'^\s*```(?:python)?\s*|\s*```\s*$','',answer.strip())
    replacement=function_edits.replacement(target,answer)
    if not replacement:
        return None
    fn=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==target)
    if ast.dump(fn.args)!=ast.dump(ast.parse(replacement).body[0].args):
        return None
    start=sum(len(x) for x in source.splitlines(keepends=True)[:fn.lineno-1])
    return source[:start]+replacement+source[start+len(ast.get_source_segment(source,fn)):]


class ReplayFailure(ValueError):
    """Only anonymous worker status and counts belong in the study log."""


class Local:
    """A matched, page-local screen followed by a full reference gate."""
    def __init__(self,source,prior,pages,task,stale):
        self.old=source
        self.html,self.expected,_=task
        self.rows,fault=implementation.run(source,self.html,'list')
        if fault:
            raise ReplayFailure('worker returned '+fault['error'])
        score=parser_trial.score(self.rows,self.expected,len(pages))
        if (score['exact_entries']!=prior['exact_entries'] or score['returned']!=prior['returned']
                or score['passed']!=prior['passed']):
            raise ReplayFailure(f"score mismatch · exact {score['exact_entries']}/{prior['exact_entries']} saved · "
                                f"returned {score['returned']}/{prior['returned']} saved")
        self.score=sim_trial.evaluate(self.rows,self.expected,len(pages),task[2],source,False)
        functions={n.name:n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)}
        self.targets=[k for k in ('definition','normalize','blocks','headword','accept_entry')
                      if k in functions and not functions[k].decorator_list]
        self.target=self.targets[0] if self.targets else None
        self.functions=functions
        correct=Counter(map(tuple,self.rows)) & Counter(self.expected)
        self.controls=[]
        self.errors=[]
        for i,t in enumerate(self.expected):
            if correct[t]:
                correct[t]-=1
                self.controls.append(i)
            else:
                self.errors.append(i)
        residual=Counter(map(tuple,self.rows))-Counter(self.expected)
        # Match exact triples first, then remaining senses by page and headword.
        # Keep raw matches in memory only. An extra row shifts all later offsets.
        from collections import defaultdict, deque
        remaining=defaultdict(deque)
        for row,count in residual.items():
            remaining[row[:2]].extend([row]*count)
        self.aligned={}
        for idx in self.errors:
            key=self.expected[idx][:2]
            if remaining[key]:
                self.aligned[idx]=remaining[key].popleft()
        self.extras=[row for queue in remaining.values() for row in queue]
        cases=[]
        indices={r[0] for r in self.extras[:4]}
        for i in self.errors[:4]:
            page,word,text=self.expected[i]
            row=self.aligned.get(i)
            neighbor=min(self.controls,key=lambda j:(self.expected[j][0]!=page,abs(j-i)),default=None)
            case=dict(position=i,site=site(pages[page],word),
                      difference=signature(text,row[2]) if row else 'missing key')
            indices.add(page)
            # Include real successors for continuation screens, never splice
            # an unrelated control page onto the end of a broken definition.
            if row and text.count('\n\n')>row[2].count('\n\n') and page+1<len(pages):
                indices.add(page+1)
            if neighbor is not None:
                p,w,_=self.expected[neighbor]
                indices.add(p)
                case['control']=dict(position=neighbor,site=site(pages[p],w))
            cases.append(case)
        self.evidence=cases
        self.clusters=Counter((c['site']['path']+' '+('missing' if isinstance(c['difference'],str) else
                'whitespace' if c['difference']['whitespace'] else
                'paragraphs' if len(set(c['difference']['paragraphs']))>1 else 'text')) for c in cases)
        if not indices and self.expected:
            indices.add(self.expected[0][0])
        self.indices=sorted(indices)
        self.subset=[self.html[i] for i in self.indices]
        self.subref=[(self.indices.index(p),w,d) for p,w,d in self.expected if p in indices]
        self.base=None
        if self.subset and len(self.subset)<len(self.html):
            sample,fault=implementation.run(source,self.subset,'list')
            if not fault and sample==[[self.indices.index(p),w,d] for p,w,d in self.rows if p in indices]:
                self.base=sample

    def prompt(self):
        if not self.target:
            return ''
        fn=self.functions[self.target]
        signatures=[f'{n.name}({ast.unparse(n.args)})' for n in self.functions.values()]
        return ('Return ONLY one replacement Python function, same signature. No imports, examples or fences. '
                'Preserve every correct row and endpoint. No special cases for particular keys, positions or counts. '
                'Tags are BeautifulSoup nodes. Check the reference convention before changing extraction. '
                'Differences give common prefix/suffix lengths and needed/remove [characters, words, punctuation]. '
                'Paragraph counts are expected then observed.\n'+json.dumps(self.evidence,ensure_ascii=False)+
                '\nAvailable functions: '+', '.join(signatures)+'\nEdit only:\n'+ast.get_source_segment(self.old,fn))

    def screen(self,code):
        if self.base is None:
            return None
        rows,fault=implementation.run(code,self.subset,'list')
        if fault:
            return fault['error']
        if delta(self.base,rows,self.subref)['lost']:
            return 'matched control regression'
        return None

    def gate(self,rows):
        counts=delta(self.rows,rows,self.expected)
        before=self.rows
        endpoints=all(not before or tuple(before[i])!=self.expected[i] or
                      (rows and tuple(rows[i])==self.expected[i]) for i in (0,-1))
        order=lambda data:[(p,w) for p,w,d in data]
        keys=order(self.expected)
        protected=all(i<len(rows) and tuple(rows[i])==self.expected[i] for i in self.controls) if order(before)==keys else True
        return dict(**counts,endpoints=bool(endpoints),controls=protected,
                    safe=bool(endpoints and protected and not counts['lost'] and
                              (order(before)!=keys or order(rows)==keys)))


def reject_key(book,source,parent,code,cases):
    fixture=[(v['pages'],v['expected'],v.get('layout'),v.get('api'),v.get('advisory')) for v in cases]
    return digest(['occurrence-v2',book,source,parent,sim_trial.fingerprint(code),fixture])


def capabilities(config,last):
    mode='focus' if config.get('solve') else 'adaptive' if config.get('learn') else 'functions' if config.get('functions') else 'classic'
    modes={
        'classic':('UCB model and retrieval','paired trial'),
        'functions':('helper edits','function driver'),
        'adaptive':('Thompson, card and AST weights','helper selection'),
        'focus':('planner, SIM, fishbone, test gate','coder and promotion')}
    entries=[dict(feature=f,status='active' if m==mode else 'suspended',
                  consumer=c,last=last.get(m)) for m,(f,c) in modes.items()]
    entries.append(dict(feature='whole-parser forecasts',status='observational' if mode=='focus' else 'suspended',
                        consumer='dashboard',last=last.get('forecast')))
    entries.append(dict(feature='joint MARL policy',status='unavailable',consumer='none',last=None))
    return dict(mode=mode,entries=entries)


def evaluate_patch(local,code,variants,trace):
    """No automatic whole-program transformations on a local edit."""
    fault=implementation.preflight(code,variants)
    if fault:
        return fault['error'],[dict(**fault,stage='fixture',method='rollback')]
    sample_error=local.screen(code)
    if sample_error:
        return sample_error,[]
    rows,fault=implementation.run(code,local.html,'list')
    if fault:
        return fault['error'],[dict(**fault,stage='reference',method='rollback')]
    trace['gate']=local.gate(rows)
    return rows,[]
