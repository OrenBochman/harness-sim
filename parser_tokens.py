"""One-token counterfactual edits on Ollama helper drafts. Never execute code here."""
import ast
import builtins
from collections import Counter, defaultdict, deque
from functools import lru_cache
import math
import random
import re
import warnings

import function_edits as edits
import learning
from meta_memory import read
from sim_portfolio import diverse
import sim_trial as sim

ARMS = ('draft', 'spin', 'multi-spin', 'fuzz')
PATTERNS = {
    'truth': r'\b(?:True|False|None|not|and|or|is|in)\b|[=<>!]',
    'boundary': r'\d|\[|\]|start|end|slice|first|last',
    'text': r"""strip|split|join|['"]|text|space|replace""",
    'structure': r'find|select|tag|class|name|parent|child|page|group',
}
FOCUS = {'false positive':'truth', 'duplicate':'truth', 'structure':'structure',
         'missing':'structure', 'order':'boundary', 'definition boundary':'boundary',
         'whitespace':'text'}


def category(a,b):
    pair = a+' '+b
    return next((k for k,pattern in PATTERNS.items() if re.search(pattern,pair)), 'other')


@lru_cache(maxsize=1024)
def grams(code):
    # Normalize formatting, including single-line helpers, before comparing patterns.
    seq = re.findall(r"\w+|[^\w\s]",ast.unparse(ast.parse(code)))
    return Counter(tuple(seq[i:i+n]) for n in (2,3) for i in range(len(seq)-n+1))


def overlap(x,y):
    return sum((x & y).values())/max(1,sum((x | y).values()))


def alternatives(answer, rows):
    """Only splice aligned tokens. Missing reasoning tokens may precede the response."""
    if not rows:
        return
    if not all(isinstance(t,dict) and isinstance(t.get('token'),str) for t in rows):
        return
    rendered = ''.join(t['token'] for t in rows)
    start = rendered.rfind(answer)
    if start<0 or not answer:
        return
    pos = -start
    for i,row in enumerate(rows):
        token = row['token']
        end = pos+len(token)
        if pos>=0 and end<=len(answer) and token.strip():
            for alt in row.get('top_logprobs') or []:
                value,lp = alt.get('token'),alt.get('logprob')
                if not isinstance(value,str) or not isinstance(lp,(int,float)):
                    continue
                if (value.strip()!=token.strip() and value.strip() and len(value)<=40
                        and not any(x in value for x in ('\n','\r','\x00','#','<|','```'))
                        and math.isfinite(lp) and lp>=-10):
                    yield lp,i,token,value,answer[:pos]+value+answer[end:]
        pos = end


def plausible(edit,role):
    """Catch obvious token substitution mistakes before a worker is allocated."""
    fn = ast.parse(edit).body[0]
    defined = {a.arg for a in fn.args.args} | set(edits.SEED) | set(edits.FILTERS) | {'re'}
    nodes = list(ast.walk(fn))
    defined.update(n.id for n in nodes if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store))
    defined.update(n.arg for n in nodes if isinstance(n,ast.arg))
    for node in nodes:
        if isinstance(node,ast.Name) and node.id not in defined and not hasattr(builtins,node.id):
            return False
        if isinstance(node,ast.BoolOp):
            if any(isinstance(x,ast.Constant) for x in node.values):
                return False
            if len({ast.dump(x) for x in node.values}) != len(node.values):
                return False
        if isinstance(node,ast.Compare):
            if any(isinstance(x,ast.Name) and x.id not in defined and hasattr(builtins,x.id)
                   for x in [node.left,*node.comparators]):
                return False
            for op,right in zip(node.ops,node.comparators):
                if (isinstance(op,(ast.In,ast.NotIn)) and isinstance(right,ast.Constant)
                        and not isinstance(right.value,(bytes,str))):
                    return False
        if isinstance(node,ast.Return) and isinstance(node.value,ast.Constant):
            if role in edits.FILTERS and type(node.value.value) is not bool:
                return False
    return True


def helper(code,role):
    try:
        fn = next(n for n in ast.parse(code).body if isinstance(n,ast.FunctionDef)
                  and n.name==role)
        return edits.replacement(role,ast.unparse(fn))
    except (SyntaxError,ValueError,RecursionError,StopIteration):
        return None


class TokenTrial:
    def __init__(self,folder):
        self.folder = folder
        self.counts = Counter()
        self.failures = defaultdict(lambda:deque(maxlen=12))
        self.success = {}
        self.fuzz = Counter()
        self.results = defaultdict(Counter)

    def arm(self,model):
        block,index = divmod(self.counts[model],len(ARMS))
        arms = list(ARMS)
        random.Random(f'tokens-v1/{model}/{block}').shuffle(arms)
        return arms[index]

    def observe(self,r):
        key = r['book'],r['helper']
        info = r.get('token_trial')
        if info:
            self.counts[r['model']] += 1
            arm = r['mutation']
            stats = self.results[arm]
            stats['attempts'] += 1
            stats['wins'] += int(r['improvement']>0)
            stats['mutated'] += int(bool(info.get('change')))
            stats['no_probs'] += int(not info['positions'])
            stats['gain'] += r['improvement']
            if arm=='fuzz' and info.get('change'):
                self.fuzz[r['cause'],info['change']['kind'],r['improvement']>0] += 1
        if r.get('ast_key'):
            if r['improvement']>0:
                self.success[key] = r['id']
            else:
                self.failures[key].append(r['id'])

    def history(self,book,role,winners):
        def load(i):
            return helper(read(self.folder/f'{i}.code.txt'),role)
        bad = [grams(code) for i in self.failures[book,role] if (code:=load(i))]
        peers = {}
        for n,w in winners.items():
            if n==book:
                continue
            code = load(w['id']) if 'id' in w else helper(read(self.folder/f'replay-{n}.txt'),role)
            if code:
                peers[n] = grams(code)
        # Supplement exact solutions with the latest improving edit per other book.
        for (n,h),i in reversed(self.success.items()):
            if len(peers)>=8:
                break
            if n!=book and h==role and n not in peers and (code:=load(i)):
                peers[n] = grams(code)
        return bad,peers

    def select(self, answer, rows, role, parts, book, winners, cause, arm, seed, seen):
        raw,_ = sim.candidate(answer)
        draft = edits.replacement(role,sim.fix_joins(raw)[0])
        info = dict(positions=len(rows),pool=0,peers=[],failures=0)
        if arm=='draft':
            return raw,info
        bad,peers = self.history(book,role,winners)
        if arm!='multi-spin':
            peers = {}
        info.update(peers=list(peers),failures=len(bad))
        base = grams(parts[role])
        rng = random.Random(seed)
        weights = {}
        for kind in (*PATTERNS,'other'):
            wins = self.fuzz[cause,kind,True]
            losses = self.fuzz[cause,kind,False]
            weights[kind] = rng.betavariate(1+wins,1+losses)
        pool = []
        used = {draft,edits.replacement(role,parts[role])}
        options = sorted(alternatives(answer,rows),reverse=True)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',SyntaxWarning)
            for lp,index,old,new,variant in options[:96]:
                text,_ = sim.candidate(variant)
                edit = edits.replacement(role,sim.fix_joins(text)[0])
                if not edit or edit in used:
                    continue
                used.add(edit)
                if not plausible(edit,role):
                    continue
                if (book,learning.key({**parts,role:edit})) in seen:
                    continue
                features = grams(edit)
                kind = category(old,new)
                if arm=='fuzz':
                    bias = 1.8*weights[kind]+.9*(kind==FOCUS.get(cause))-.8*(kind=='other')
                else:
                    bias = 2*overlap(base,features)-3*max((overlap(f,features) for f in bad),default=0)
                    bias += 2*max((overlap(f,features) for f in peers.values()),default=0)
                change = dict(index=index,old=old,new=new,logprob=lp,kind=kind)
                weight = math.exp(.35*lp+bias)
                pool.append((dict(features=features,text=text,change=change),weight))
                if len(pool)>=24:
                    break
        info['pool'] = len(pool)
        if not pool:
            info['fallback'] = 'no probabilities' if not rows else 'no eligible alternative'
            return raw,info
        # Greedy conditional DPP in token n-gram space, anchored on the incumbent.
        selected = diverse([(dict(features=base),1000.)]+pool,2)
        winner = selected[1][0] if len(selected)>1 else max(pool,key=lambda x:x[1])[0]
        info['change'] = winner['change']
        return winner['text'],info
