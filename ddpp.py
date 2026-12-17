"""Isolated, grammar-constrained token search on synthetic lexicon filters."""
from collections import Counter
from itertools import combinations
import json
import math
import random
from time import monotonic
from urllib.request import Request, ProxyHandler, build_opener

ARMS = ('sample','beam','dpp','walk','bucket','diverse-beam','nudge','repel',
        'spin','multi-spin','fuzz')
CHECKS = ('blank word','empty definition','seen pair','index page','link only','no heading')
# Synthetic corpora share some conventions but disagree on others.
TARGETS = ((1,1,1,1,0,0),(1,0,1,1,1,0),(1,1,0,1,0,1),(1,1,1,0,1,0))


def fixtures(count):
    return [set(c) for size in count for c in combinations(range(len(CHECKS)),size)]


def accepts(mask, flags):
    return not any(mask[i] for i in flags)


def accuracy(mask,target,cases):
    return sum(accepts(mask,x)==accepts(target,x) for x in cases)/len(cases)


class Distribution:
    """Fixed synthetic prior or constrained top-logprob continuation on loopback."""
    def __init__(self, model=None):
        self.model = model
        self.calls = self.input_tokens = self.singletons = 0
        self.cache = {}

    def __call__(self, prefix):
        if prefix not in self.cache:
            self.cache[prefix] = self.probabilities(prefix)
        return self.cache[prefix]

    def probabilities(self,prefix):
        if not self.model:
            p = (.78,.60,.48,.42,.21,.16)[len(prefix)]
            p += .08 if prefix and prefix[-1] else -.03
            return {0:1-p,1:p}
        prompt = ('# Each bit enables a rejection rule for dictionary entries.\n'
                  '# Use only 0 or 1. Order: '+', '.join(CHECKS)+'\n'
                  'reject_flags = ('+''.join(str(t)+',' for t in prefix))
        req = Request('http://127.0.0.1:11434/api/generate',json.dumps(dict(
            model=self.model,prompt=prompt,raw=True,stream=False,logprobs=True,
            top_logprobs=16,keep_alive='15m',options=dict(num_predict=1,num_ctx=4096,
                                                       seed=17,temperature=1.0))).encode(),
            {'Content-Type':'application/json'})
        with build_opener(ProxyHandler({})).open(req,timeout=120) as response:
            data = json.load(response)
        self.calls += 1
        self.input_tokens += data.get('prompt_eval_count') or 0
        top = (data.get('logprobs') or [{}])[0].get('top_logprobs',[])
        weights = Counter()
        for item in top:
            token = item['token'].strip()
            if token in ('0','1'):
                weights[int(token)] += math.exp(item['logprob'])
        if not weights:
            raise ValueError('No legal bit in Ollama top logprobs at '+repr(prefix))
        self.singletons += len(weights)==1
        return {k:v/sum(weights.values()) for k,v in weights.items()}


def pick_dpp(candidates,width):
    """Greedy MAP on a quality-weighted kernel of positional and bigram features."""
    vectors = []
    for seq,score in candidates:
        v = Counter((i,t) for i,t in enumerate(seq))
        v.update(('pair',a,b) for a,b in zip(seq,seq[1:]))
        scale = math.exp(score/2)/math.sqrt(sum(x*x for x in v.values()))
        vectors.append({k:x*scale for k,x in v.items()})
    chosen = []
    for _ in range(min(width,len(vectors))):
        norms = [sum(x*x for x in v.values()) for v in vectors]
        i = max(range(len(norms)),key=norms.__getitem__)
        if norms[i]<1e-12:
            break
        chosen.append(candidates[i])
        basis = {k:x/math.sqrt(norms[i]) for k,x in vectors[i].items()}
        for v in vectors:
            projection = sum(x*v.get(k,0) for k,x in basis.items())
            for k,x in basis.items():
                v[k] = v.get(k,0)-projection*x
    return chosen


class Search:
    def __init__(self,arm,rng,dist,others):
        self.arm,self.rng,self.dist,self.others = arm,rng,dist,others
        self.bad = Counter()  # Trie keyed by complete token prefixes.
        self.best = None
        self.score = -1
        self.edges = Counter()
        self.expansions = 0

    def expand(self,seq,score):
        self.expansions += 1
        probs = self.dist(seq)
        rng,arm = self.rng,self.arm
        if arm=='sample':
            token = rng.choices(list(probs),list(probs.values()))[0]
            return [(seq+(token,),0)]
        if arm=='walk':
            # Metropolis walk on the two legal token neighbours.
            token = self.best[len(seq)] if self.best else max(probs,key=probs.get)
            if token not in probs:
                token = next(iter(probs))
            for _ in range(rng.randint(1,4)):
                other = 1-token
                if rng.random()<probs.get(other,0)/probs[token]:
                    token = other
            return [(seq+(token,),0)]
        result = []
        for token,p in probs.items():
            path = seq+(token,)
            i = len(seq)
            logp = math.log(p)
            if arm=='bucket':
                # Hop uniformly inside a quantized log-probability bucket.
                logp = .8*math.floor(logp/.8)
            if arm=='nudge':
                # Subtract the log probability of a sharper, mode-seeking prior.
                sharp = p*p/sum(q*q for q in probs.values())
                logp -= .3*math.log(max(sharp,1e-12))
            if arm in ('repel','spin','multi-spin'):
                logp -= .85*math.log1p(self.bad[path])
            if arm in ('spin','multi-spin') and self.best:
                logp += .65*(token==self.best[i])
            if arm=='multi-spin' and self.others:
                logp += .65*sum(m[i]==token for m in self.others)/len(self.others)
            if arm=='fuzz' and self.best:
                logp += .65*math.log1p(self.edges[i])*(token!=self.best[i])
            noise = -.48*math.log(-math.log(max(1e-12,rng.random())))
            result.append((path,score+logp+noise))
        return result

    def draw(self):
        beam = [((),0)]
        for _ in CHECKS:
            choices = [c for seq,score in beam for c in self.expand(seq,score)]
            if self.arm=='beam':
                beam = sorted(choices,key=lambda c:-c[1])[:3]
            elif self.arm=='diverse-beam':
                beam = []
                while choices and len(beam)<3:
                    def weight(c):
                        return c[1]-.5*sum(c[0][-1]==prev[0][-1] for prev in beam)
                    winner = max(choices,key=weight)
                    beam.append(winner)
                    choices.remove(winner)
            else:
                beam = pick_dpp(choices,3)
        return [seq for seq,_ in beam]

    def update(self,seq,score,errors):
        if score>self.score:
            self.best,self.score = seq,score
            self.edges = Counter(i for case in errors for i in case)
        else:
            for i in range(1,len(seq)+1):
                self.bad[seq[:i]] += 1


def run(arm,seed,dist,budget):
    rng = random.Random(seed)
    train,holdout = fixtures([0,1]),fixtures([2,3])
    others = []
    for book,target in enumerate(TARGETS,1):
        search = Search(arm,rng,dist,others)
        start = monotonic()
        seen = set()
        first = None
        used = 0
        while used<budget:
            for seq in search.draw():
                used += 1
                seen.add(seq)
                errors = [x for x in train if accepts(seq,x)!=accepts(target,x)]
                search.update(seq,1-len(errors)/len(train),errors)
                if not errors and first is None:
                    first = used
                if used>=budget:
                    break
        if first:
            others.append(search.best)
        yield dict(arm=arm,seed=seed,book=book,attempts=used,distinct=len(seen),
                   train=search.score,holdout=accuracy(search.best,target,holdout),
                   first=first,expansions=search.expansions,seconds=monotonic()-start,
                   best=search.best)


def benchmark(args,folder):
    if args.budget<1 or args.seeds<1:
        raise ValueError('Budget and seeds must be positive')
    folder.mkdir(parents=True,exist_ok=False)
    print('Synthetic filter experiment',folder,flush=True)
    dist = Distribution(args.model)
    with (folder/'results.jsonl').open('w') as out:
        for arm in ARMS:
            rows = []
            for seed in range(args.seeds):
                for row in run(arm,seed,dist,args.budget):
                    print(json.dumps(row),file=out,flush=True)
                    rows.append(row)
            print(f"{arm:14} solves {sum(r['first'] is not None for r in rows):3}/{len(rows)}"
                  f"  held out {sum(r['holdout'] for r in rows)/len(rows):.3f}"
                  f"  unique {sum(r['distinct'] for r in rows)/len(rows):.1f}",flush=True)
    info = dict(model=args.model or 'synthetic',budget=args.budget,seeds=args.seeds,
                calls=dist.calls,input_tokens=dist.input_tokens,singletons=dist.singletons,
                distribution={''.join(map(str,k)):v for k,v in dist.cache.items()})
    (folder/'distribution.json').write_text(json.dumps(info,indent=2))
    return 0
