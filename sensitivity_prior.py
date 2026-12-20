"""Transfer diagnostic sensitivity to repair ranking at solver startup."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isfinite

from meta_memory import read

# Match the conceptual intervention even for wrappers around extract().
HELPERS = dict(continuation=('blocks',), coverage=('blocks','accept_page'),
               boundary=('headword',), label=('headword',), filter=('accept_entry','extract.emit'),
               text=('definition','normalize'), order=('extract',), layout=('extract',))
METRICS = dict(coverage='recall', extras='precision', boundary='precision',
               continuation='exact_f1', text='exact_f1')


def estimate(rows):
    """Each eligible winner gets equal weight, regardless of its AST size."""
    counts = defaultdict(Counter)
    for row in rows:
        if 'error' in row or 'delta' not in row:
            continue
        delta = row['delta']
        if not all(isfinite(delta[k]) and -1 <= delta[k] <= 1 for k in set(METRICS.values())):
            continue
        c = counts[row['book'],row['helper']]
        c['n'] += 1
        for metric in set(METRICS.values()):
            # For text repairs isolate damage with unchanged precision and recall.
            if metric=='exact_f1' and (delta['precision'] or delta['recall']):
                continue
            c[metric] += int(delta[metric]<0)
    priors = {}
    for defect,metric in METRICS.items():
        for family,helpers in HELPERS.items():
            rates = {}
            for book in sorted({b for b,h in counts if h in helpers}):
                c = sum((counts.get((book,h),Counter()) for h in helpers),Counter())
                rates[book] = c[metric]/c['n']
            if rates:
                rate = sum(rates.values())/len(rates)
                priors[defect,family] = dict(metric=metric,books=list(rates),rate=round(rate,6),
                                              tilt=round(.25*rate,6))
    return priors


def validated(study,folder):
    import mutation_trial
    snap = json.loads(read(folder/'snapshot.json') or '{}')
    if snap.get('status')!='Complete' or snap.get('study')!=study.name:
        return {}
    manifest = json.loads(read(folder/'manifest.json'))
    if manifest['study']!=study.name or manifest['limit'] or snap['name']!=folder.name:
        return {}
    books = manifest['books']
    current = mutation_trial.prepare(study,','.join(books),0)['books']
    expected = set()
    for n,spec in books.items():
        if any(spec[k]!=v for k,v in current[n].items()):
            return {}
        baseline = snap['baseline'][n]
        if baseline['winner']!=spec['winner'] or not baseline['values']['passed']:
            return {}
        expected.update((int(n),key) for key in spec['keys'])
    rows = snap['rows']
    if len(rows)!=snap['total'] or len(rows)!=len(expected) or expected!={(r['book'],r['key']) for r in rows}:
        return {}
    return estimate(rows)


def load(study):
    root = study.parent/'mutations'
    if root.is_symlink() or not root.is_dir():
        return {},''
    for folder in sorted(root.iterdir(),reverse=True):
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            priors = validated(study,folder)
        except (OSError,ValueError,TypeError,KeyError,AttributeError,SyntaxError):
            continue
        if priors:
            # Identical reruns must not renew a parent's screening budget.
            digest = sha256(json.dumps(sorted(priors.items()),sort_keys=True).encode()).hexdigest()[:16]
            return priors,digest
    return {},''
