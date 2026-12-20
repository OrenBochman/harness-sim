"""Compact local experience cards with lexical and optional Ollama embeddings."""
from collections import defaultdict
import json
import re
from urllib.request import Request, build_opener, ProxyHandler

import learning as L


def embed(texts, model):
    req = Request('http://127.0.0.1:11434/api/embed',
                  json.dumps(dict(model=model,input=texts,keep_alive='10m')).encode(),
                  {'Content-Type':'application/json'})
    with build_opener(ProxyHandler({})).open(req,timeout=120) as response:
        vectors = json.load(response)['embeddings']
    if len(vectors)!=len(texts):
        raise ValueError('Wrong embedding count')
    return vectors


def parse_review(answer, role):
    fields = {}
    for line in answer.splitlines():
        name,_,value = line.partition('=')
        fields[name.strip().lower()] = ' '.join(value.split())[:140]
    result = dict(probe=fields.get('probe') if fields.get('probe') in L.PROBES else 'boundaries')
    if fields.get('check') in ('missing','extra','wrong_text','duplicates','order_ok'):
        result['check'] = fields['check']
    for name in ('hypothesis','coder','harness'):
        result[name] = fields.get(name,'')
    if fields.get('action') in ('add','split') and fields.get('helper') in L.ROLES:
        name = re.sub('[^a-z0-9 ]','',result['hypothesis'].lower())[:65].strip()
        if name:
            result['split'] = dict(name=name,helper=fields['helper'],action=fields['action'])
    return result


def review_prompt(book, cause, role, outcome, probe, move):
    return (f'Book {book}. Hypothesis: {cause}. Edited {role}. {outcome}. '
            f'Anonymous structural probe: {probe}. Propose {move} using evidence only. '
            'Use short text, one field per line. No code. '
            'Specify a concrete fix and a regression example. Fill each key with your answer. '
            'Keys: hypothesis=, coder=, harness=. Append one answer per key. Then select:\n'
            'check=missing or extra or wrong_text or duplicates or order_ok\n'
            'action=add or split\nhelper='+
            ' or '.join(L.ROLES)+'\nprobe=links or boundaries or containers')


class Cards:
    def __init__(self, folder, model, policy):
        self.folder, self.model, self.policy = folder, model, policy
        self.cards, self.dense, self.trace = {}, {}, defaultdict(list)
        self.cache = folder/'card-vectors.jsonl'
        if model and self.cache.exists():
            with self.cache.open() as stream:
                for line in stream:
                    try:
                        card = json.loads(line)
                        if card['model']==model:
                            self.dense[card['id']] = card['vector']
                    except (ValueError,KeyError):
                        continue

    def observe(self, r):
        helper = r.get('helper')
        if not helper:
            return
        n,i = r['book'],r['id']
        if r.get('learning'):
            source = r.get('card_id')
            # A withheld recommendation must not receive immediate card credit.
            if source and r.get('distinct_credit'):
                self.trace[n] = [(j,k) for j,k in self.trace[n] if k!=source]
            if source or r.get('arm')=='pass':
                self.trace[n].append((i,source))
            # Eligibility trace for the three latest retrieved cards on this book.
            self.trace[n] = self.trace[n][-3:]
            for age,(_,k) in enumerate(reversed(self.trace[n])):
                if k in self.cards:
                    target = .6**age * min(1,10*r['improvement'])
                    self.policy.cards.update(self.cards[k]['vector'],target)
        if not (r.get('review') or r.get('improvement') or
                (not r.get('learning') and r.get('reward') and not r.get('duplicate'))):
            return
        review = r.get('review',{})
        msg = (f"B{n} {helper} {r.get('cause',L.primary(r))} "
               f"{r.get('exact_entries',0)}/{r.get('expected','?')} "
               f"gain {r.get('improvement',0):.4f} " +
               ' '.join(review.get(k,'') for k in ('hypothesis','coder','harness'))).strip()[:360]
        self.cards[i] = dict(text=msg,vector=L.text_vector(msg),book=n,role=helper,
                             value=r.get('improvement',0),id=i)

    def batch(self, report):
        if not self.model:
            return
        todo = [k for k in self.cards if k not in self.dense][-32:]
        if not todo:
            return
        try:
            vectors = embed([self.cards[k]['text'] for k in todo],self.model)
            with self.cache.open('a') as out:
                for i,v in zip(todo,vectors):
                    self.dense[i] = v
                    print(json.dumps(dict(id=i,model=self.model,vector=v)),file=out)
        except (OSError,ValueError,KeyError,TypeError):
            report('Embedding service unavailable · using local sparse vectors')
            self.model = None

    def retrieve(self, book, role, cause, rng):
        if not self.cards:
            return None
        query = L.text_vector(f'B{book} {role} {cause}')
        recent = list(self.cards.values())[-150:]
        relevant = [c for c in self.cards.values() if c['book']==book or c['value']>0][-150:]
        verified = [c for c in self.cards.values() if c['id'] < 0 and c['role']==role]
        pool = {c['id']:c for c in recent+relevant+verified}
        anchor = next((self.dense[k] for k in reversed(pool) if k in self.dense and
                       pool[k]['book']==book),None)
        def rank(c):
            vector = c['vector']
            cost = self.policy.cards.predict(vector)
            score = L.dot(vector,query)+cost+.3*(book==c['book'])+.2*(c['role']==role)
            if anchor and c['id'] in self.dense:
                score += .25*sum(x*y for x,y in zip(anchor,self.dense[c['id']]))
            return score + min(.2,c['value'])
        ranked = sorted(pool.values(),key=rank,reverse=True)
        if rng.random()<.2:
            return rng.choice(ranked[:6])
        return ranked[0]
