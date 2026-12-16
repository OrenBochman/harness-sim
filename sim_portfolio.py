"""Optional retrieval arm. Select diverse existing programs, never modify logits."""
from collections import Counter
from math import sqrt
import re

from meta_memory import bm25


def tokens(text):
    text = re.sub(r'\.c\d+', '', text.lower())
    return Counter(re.findall(r'\b(?:h[1-6]|[a-z_]+)\b', text))


def diverse(entries, limit=6):
    """Greedy DPP MAP approximation on quality-weighted normalized feature rows."""
    vectors = []
    for item, weight in entries:
        counts = item['features']
        scale = weight / sqrt(sum(counts.values()) or 1)
        vectors.append({k:sqrt(v)*scale for k,v in counts.items()})
    chosen = []
    for _ in range(min(limit,len(entries))):
        norms = [sum(x*x for x in v.values()) for v in vectors]
        i = max(range(len(norms)), key=norms.__getitem__)
        if norms[i] < 1e-10:
            break
        chosen.append(entries[i])
        basis = {k:x/sqrt(norms[i]) for k,x in vectors[i].items()}
        for vector in vectors:
            dot = sum(x*vector.get(k,0) for k,x in basis.items())
            for k,x in basis.items():
                vector[k] = vector.get(k,0) - dot*x
    return chosen


def select(pool, layout, query, rng, evidence):
    # Unlike the original index, retain one-letter HTML tags and drop task boilerplate.
    query = ' '.join(tokens(query))
    scores = bm25(query,[item['features'] for item in pool], tokenizer=tokens)
    peak = max(scores) or 1
    ranked = []
    for item, score in zip(pool,scores):
        if score <= 0:
            continue
        wins, tries = evidence.get((layout,item['key']), (0,0))
        # Beta(1,1) posterior for any positive replay on this target layout.
        posterior = (wins+1)/(tries+2)
        weight = (score/peak) * posterior * (1 if layout==item['layout'] else .5)
        ranked.append((item,weight*(.5+item['reward'])))
    if not ranked:
        return None, 'no-overlap'
    ranked.sort(key=lambda pair:pair[1],reverse=True)
    shortlist = ranked[:32]
    core = diverse(shortlist)
    selected = {item['key'] for item,_ in core}
    recent = sorted(shortlist,key=lambda pair:pair[0]['sequence'],reverse=True)[:4]
    tail = [pair for pair in ranked if pair[0]['key'] not in selected]
    lane = rng.choices(['core','recent','tail'],[6,2,2 if tail else 0])[0]
    entries = {'core':core,'recent':recent,'tail':tail}[lane] or shortlist
    return rng.choices([item for item,_ in entries],[weight for _,weight in entries])[0],lane
