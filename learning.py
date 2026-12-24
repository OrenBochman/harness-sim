"""Local value models and policies for one-function parser search."""
import ast
from collections import Counter, defaultdict
import hashlib
import math
import re

import function_edits as edits
from sim_portfolio import diverse

ROLES = tuple(edits.SEED) + tuple(edits.FILTERS)
PROBES = ('links', 'boundaries', 'containers')
STRATEGIES = ('minimal', 'creative', 'random', 'diverse')


def upgrade(parts):
    return {**edits.SEED, **edits.FILTERS, **parts}


def key(parts):
    return hashlib.sha256(ast.dump(ast.parse(edits.assemble(upgrade(parts)))).encode()).hexdigest()


def temperature(stale):
    return min(1.05, .35 + .1*stale)


def quality(r):
    if r.get('passed'):
        return 1.
    if 'error' in r:
        return 0.
    # Runtime- and length-independent reference quality. Reserve 5% for exact order.
    return round(.15*r['precision'] + .15*r['recall'] +
                 .30*r['definition_f1'] + .35*r['exact_f1'], 8)


def gain(old, new):
    return max(0., round(new-old, 8))


def feature_occurrences(code):
    """Emit the same features used for prediction, with source lines for attribution."""
    tree = ast.parse(code)
    # Operator nodes can be singletons. Carry line numbers per occurrence.
    queue = [(tree,1)]
    for node,parent_line in queue:
        line = getattr(node,'lineno',parent_line)
        name = type(node).__name__
        yield line,name
        for child in ast.iter_child_nodes(node):
            queue.append((child,line))
            yield line,name+'>'+type(child).__name__
        if isinstance(node, ast.Attribute):
            yield line,'.'+node.attr
        if isinstance(node, ast.Constant):
            yield line,'literal/'+repr(node.value)[:40]
        if isinstance(node, ast.Name):
            yield line,'name/'+node.id


def ast_features(code):
    return Counter(key for _,key in feature_occurrences(code))


def vector(counts):
    scale = math.sqrt(sum(counts.values()) or 1)
    return {k:math.sqrt(v)/scale for k,v in counts.items()}


def dot(x, y):
    return sum(v*y.get(k,0) for k,v in x.items())


class Linear:
    """Online normalized linear regression on a bounded observed target."""
    def __init__(self):
        self.weights = Counter()

    def predict(self, features):
        return dot(self.weights, features) if len(self.weights)<len(features) else dot(features,self.weights)

    def update(self, features, target):
        delta = .15 * (target-self.predict(features))
        for k,v in features.items():
            self.weights[k] += delta*v


def text_vector(text):
    # Compact sparse hashing embedding. Stable across Python restarts.
    terms = re.findall(r'[a-z0-9_]+',text.lower())
    return vector(Counter(int.from_bytes(hashlib.blake2s(w.encode(),digest_size=2).digest(),'big')
                          % 1024 for w in terms))


def primary(r):
    c = r.get('checks',{})
    if r.get('passed'):
        return 'solved'
    if r.get('error'):
        return 'execution'
    if not r.get('correct_page_and_word'):
        return 'structure'
    if c.get('extra',0) > c.get('missing',0)+c.get('wrong_text',0):
        return 'duplicate' if c.get('duplicates',0)*2>=c['extra'] else 'false positive'
    if c.get('missing',0) > c.get('wrong_text',0):
        return 'missing'
    if c.get('whitespace_only',0)>c.get('wrong_text',0):
        return 'whitespace'
    if c.get('wrong_text'):
        return 'definition boundary'
    return 'order'


PRIORS = {
    'false positive': ('accept_entry','accept_page','headword'),
    'duplicate': ('accept_entry','headword'),
    'structure': ('blocks','headword'),
    'missing': ('headword','blocks','accept_page'),
    'whitespace': ('normalize','definition'),
    'definition boundary': ('definition','headword'),
    'order': ('blocks','accept_entry'),
    'execution': ('blocks','headword'),
    'solved': ('normalize','definition'),
}


def progress(r):
    c = r.get('checks',{})
    return (f"Exact {r.get('exact_entries',0)}/{r.get('expected','?')}, "
            f"missing {c.get('missing','?')}, extra {c.get('extra','?')}, "
            f"duplicates {c.get('duplicates','?')}, wrong definitions {c.get('wrong_text','?')}, "
            f"whitespace {c.get('whitespace_only','?')}, ordered {c.get('order_ok','?')}.")


def probe(pages, kind):
    """Allowlisted structural probes. No class values, links, or text leave this function."""
    counts = Counter()
    for page in pages:
        tags = page.find_all(['p','a','li','div','dt','dd','h1','h2','h3','b','strong','span'])
        if kind == 'links':
            for tag in tags:
                if tag.name == 'a':
                    parent = tag.parent.name
                    counts[(parent if parent in ('p','div','span','li') else 'other')+
                           (' href' if tag.has_attr('href') else ' anchor')] += 1
        elif kind == 'containers':
            for tag in tags:
                if tag.name in ('p','div','li','dt','dd'):
                    first = tag.find(recursive=False)
                    name = getattr(first,'name',None)
                    counts[tag.name+'>'+ (name if name in ('b','a','span','strong','p') else 'other')] += 1
        else:
            blocks = [tag for tag in tags if tag.name in ('p','li','dt','dd','h1','h2','h3')]
            for label,tag in zip(('first','second','last'),blocks[:2]+blocks[-1:]):
                counts[label+' '+tag.name+(' nonempty' if tag.get_text(strip=True) else ' empty')] += 1
    return dict(counts.most_common(8))


class Policy:
    def __init__(self, half_life=30):
        if float(half_life) <= 0:
            raise ValueError('half_life must be positive')
        self.code = Linear()
        self.cards = Linear()
        self.beta = defaultdict(lambda:[0,0])
        self.stale = Counter()
        self.last = Counter()
        self.causes = Counter()
        self.splits = defaultdict(list)
        self.tests = defaultdict(lambda:[0,0.])
        self.visits = Counter()
        # Half-life is 30 policy uses.  Aging is lazy per arm, so observe and
        # draw never replay or scan the historical attempt ledger.
        self.beta_half_life = float(half_life)
        self.beta_decay = 2 ** (-1 / self.beta_half_life)
        self._beta_clock = 0
        self._beta_seen = Counter()

    def _age_beta(self, k):
        elapsed = self._beta_clock - self._beta_seen[k]
        if elapsed:
            factor = self.beta_decay ** elapsed
            self.beta[k][0] *= factor
            self.beta[k][1] = (self.beta[k][1] * factor)
            self._beta_seen[k] = self._beta_clock
        return self.beta[k]

    def draw(self, k, rng):
        wins, tries = self._age_beta(k)
        return rng.betavariate(1+wins, 1+tries-wins)

    def choose(self, n, current, rng):
        cause = primary(current)
        options = PRIORS[cause]
        stale = self.stale[n]
        if stale < 2:
            strategy = 'minimal'
        elif stale < 4:
            strategy = 'creative'
        elif stale % 4 == 0:
            strategy = 'random'
        elif stale % 4 == 1 or stale % 4 == 3:
            strategy = 'diverse'
        else:
            strategy = max(STRATEGIES,key=lambda s:self.draw(('prompt',cause,s),rng))
        role = max(options,key=lambda h:self.draw(('target',cause,h),rng))
        if not self.visits[n]:
            role = options[0]
        if strategy == 'random':
            role = rng.choice(ROLES)
        alternatives = self.splits[n,cause]
        if alternatives and strategy != 'random':
            name,role = max(alternatives+[(cause,role)],key=lambda h:self.draw(('idea',n,h[0]),rng))
        else:
            name = cause
        return role,strategy,cause,name

    def book(self, choices, incumbents, turn):
        def score(n):
            return incumbents.get(n,{}).get('score',0)
        # Interleave near-solves, lowest coverage and least recently worked.
        mode = turn%4
        if mode in (1,3):
            return min(choices,key=lambda n:(self.last[n],n))
        return min(choices,key=lambda n:((score(n) if mode==0 else -score(n))
                                       + .03*self.visits[n], self.last[n]))

    def observe(self, r):
        n, role = r['book'],r['helper']
        win = r['improvement']>0
        self.visits[n] += 1
        self._beta_clock += 1
        self.last[n] = r['id']
        self.stale[n] = 0 if win else self.stale[n]+1
        for k in [('target',r['cause'],role),('prompt',r['cause'],r.get('prompt_strategy',r['mutation'])),
                  ('idea',n,r['hypothesis']),('model',role,r['model'])]:
            wins, tries = self._age_beta(k)
            wins += int(win)
            tries += 1
            self.beta[k][0], self.beta[k][1] = wins, tries
        if not win:
            self.causes[r['cause']] += 1
        stage = r.get('reject_stage')
        if stage:
            self.tests[stage][0] += 1
            self.tests[stage][1] += 1/(1+r['evaluation_seconds'])
        split = r.get('split')
        if split and len(self.splits[n,r['cause']])<6:
            pair = (split['name'],split['helper'])
            if pair not in self.splits[n,r['cause']]:
                self.splits[n,r['cause']].append(pair)

    def direction(self, code):
        features = ast_features(code)
        useful = sorted(features,key=lambda k:self.code.weights[k],reverse=True)
        return [k for k in useful if self.code.weights[k]>0 and k.startswith('.')][:3]

    def pick(self, candidates, base):
        """Greedy DPP selection conditioned on the incumbent syntax."""
        anchor = dict(features=ast_features(base))
        entries = [(anchor,10.)]
        for c in candidates:
            c['features'] = ast_features(c['edit'])
            value = self.code.predict(vector(c['features']))
            entries.append((c,math.exp(2*max(-1,min(1,value)))))
        selected = diverse(entries,2)
        return selected[1][0] if len(selected)>1 else candidates[0]

    def chart(self):
        lines = ['# Parser hypothesis ledger','',
                 'Each non-improvement has one primary incumbent symptom. '
                 'Branch counts are attempts without improvement. '
                 'Fix probabilities below use independent Beta(1,1) priors.','',
                 '```mermaid','ishikawa-beta','  Parser edits without improvement']
        for cause,count in self.causes.most_common():
            lines.append('    '+cause)
            for k,(wins,tries) in sorted(self.beta.items()):
                if k[:2]==('target',cause) and tries>wins:
                    lines.extend(['      '+k[2], '        '+str(tries-wins)])
        if not self.causes:
            lines.append('    No failures yet')
        lines.extend(['```','','| Symptom | Helper | Improved / tried | Predictive probability |',
                      '|---|---|---:|---:|'])
        for k,(wins,tries) in sorted(self.beta.items()):
            wins,tries = self._age_beta(k)
            if k[0]=='target' and tries:
                lines.append(f'| {k[1]} | {k[2]} | {wins}/{tries} | {(wins+1)/(tries+2):.1%} |')
        lines.extend(['','## Suggested hypotheses',''])
        for (n,cause),children in sorted(self.splits.items()):
            for name,role in children:
                wins,tries = self.beta['idea',n,name]
                lines.append(f'- Book {n} / {cause} / {name} → {role} ({wins}/{tries})')
        return '\n'.join(lines)+'\n'
