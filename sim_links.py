"""Read-only lineage and an optional randomized collaboration policy."""
from collections import Counter, defaultdict
import re


def substantive(text):
    # Triage only. An actual test or edit requires independent verification.
    s = (text or '').strip().lower()
    return (len(s.split()) >= 3 and s not in {
        'one regression check', 'one concrete fix', 'verify that after',
        'likely structural cause', 'one regression check.'}
        and not re.fullmatch(r'exact\s+[\d /]+', s))


def matched_withholding(history):
    """Compare explicitly labeled delivered/withheld rows on matched keys."""
    groups = defaultdict(lambda: defaultdict(list))
    for row in history:
        group = row.get('withholding_group')
        if group not in ('delivered', 'withheld'):
            continue
        key = (row.get('book'), row.get('helper'), row.get('model'), row.get('cause'))
        groups[key][group].append(row)
    pairs = []
    for key, sides in groups.items():
        if not sides['delivered'] or not sides['withheld']:
            continue
        delivered, withheld = sides['delivered'], sides['withheld']
        d_gain = sum(float(r.get('improvement', 0)) for r in delivered) / len(delivered)
        w_gain = sum(float(r.get('improvement', 0)) for r in withheld) / len(withheld)
        pairs.append(dict(book=key[0], helper=key[1], model=key[2], cause=key[3],
                          delivered_n=len(delivered), withheld_n=len(withheld),
                          delivered_gain=round(d_gain, 8), withheld_gain=round(w_gain, 8),
                          gain_delta=round(d_gain-w_gain, 8),
                          delivered_wins=sum(bool(r.get('improvement')) for r in delivered),
                          withheld_wins=sum(bool(r.get('improvement')) for r in withheld)))
    return dict(matched=len(pairs), pairs=pairs, eligible=bool(pairs), causal_claim=False)


def lineage(history, metrics):
    """Separate exposure, measured outcomes and code ancestry from causality."""
    sources, links, requests, trial = {}, [], [], defaultdict(Counter)
    by_book, waiting = defaultdict(list), {}
    recent, delayed = defaultdict(list), {}
    for r in history:
        n, i = r['book'], r['id']
        by_book[n].append(r)
        view = r.get('review') or {}
        if n in waiting:
            prior = waiting.pop(n)
            prior['next'] = i
            prior['probe_match'] = r.get('probe') == prior['probe']
        if view:
            item = dict(id=i, probe=view.get('probe'), book=n, uses=0, gains=[],
                        status=('Unverified' if substantive(view.get('harness')) else
                                'Needs clarification' if view.get('harness') else 'No request'))
            requests.append(item)
            waiting[n] = item
            sources[i] = item
        if r.get('arm') in ('pass','cooperate'):
            stat = trial[r['arm']]
            stat['attempts'] += 1
            stat['wins'] += int(r['improvement']>0)
            stat['gain'] += r['improvement']
        card = r.get('card_id')
        if card and r.get('distinct_credit'):
            recent[n] = [k for k in recent[n] if k!=card]
        if card or r.get('arm')=='pass':
            recent[n] = [card]+recent[n][:2]
        if r.get('improvement'):
            delayed[i] = [dict(id=k, age=j, target=.6**j * min(1,10*r['improvement']))
                          for j,k in enumerate(recent[n]) if k and k in metrics]
        if not card or card not in metrics or card >= i:
            continue
        origin = metrics[card]
        if card in sources:
            sources[card]['uses'] += 1
            if r['improvement']>0:
                sources[card]['gains'].append(i)
        links.append(dict(source=card, target=i,
                          cross=origin.get('model')!=r.get('model'),
                          same_book=origin.get('book')==n,
                          reviewed=bool(origin.get('review')),
                          suggestion=substantive((origin.get('review') or {}).get('coder')),
                          gain=r['improvement']))
    for item in requests:
        source = metrics[item['id']]
        v = source['review']
        branch = v.get('split')
        # Match the exact label and target. A match is evidence of selection only.
        for r in by_book[item['book']]:
            if r['id']<=item['id']:
                continue
            if (branch and 'branch' not in item and r.get('hypothesis')==branch['name']
                    and r.get('helper')==branch['helper'] and r.get('cause')==source.get('cause')):
                item['branch'] = r['id']
            key = v.get('check')
            checks = r.get('checks') or {}
            if key and key in checks and 'receipt' not in item and not r.get('reject_stage'):
                item['receipt'] = dict(id=r['id'],check=key,observed=checks[key])
            if r.get('passed') and 'pass' not in item:
                item['pass'] = r['id']
    chains = []
    for card_id, source in sorted(sources.items()):
        origin = metrics[card_id]
        retrieved = [r for r in history if r.get('card_id') == card_id]
        chains.append(dict(
            card_id=card_id,
            authored=dict(attempt=card_id, book=source['book'],
                          hypothesis=(origin.get('hypothesis') or
                                      (origin.get('review') or {}).get('coder')),
                          harness=(origin.get('review') or {}).get('harness')),
            retrieval=[dict(attempt=r['id'], model=r.get('model'), included=True,
                            prompt=r.get('prompt_strategy'), arm=r.get('arm'))
                       for r in retrieved],
            adopted=[dict(attempt=r['id'], helper=r.get('helper'),
                          edit=r.get('ast_key') or r.get('sha256'),
                          gain=r.get('improvement', 0))
                     for r in retrieved if r.get('improvement', 0) > 0],
            tests=[dict(attempt=r['id'], checks=r.get('checks')) for r in retrieved
                   if r.get('checks') and not r.get('reject_stage')],
            later_gains=[dict(attempt=r['id'], gain=r.get('improvement', 0))
                         for r in history if r['id'] > card_id
                         and r.get('improvement', 0) > 0
                         and (r.get('card_id') == card_id or r.get('base_id') == card_id)],
        ))
    legacy = {r[k] for r in history for k in ('card_id','base_id') if r.get(k)}
    return dict(links=links, requests=requests, trial=trial, delayed=delayed,
                chains=chains, withholding=matched_withholding(history),
                earlier=[{k:metrics[i].get(k) for k in ('id','book','helper','model')}
                         for i in sorted(legacy) if i in metrics and not metrics[i].get('learning')])


class Collaboration:
    """Thompson sampling between a targeted cross-model request and solo work."""
    def __init__(self):
        self.latest = {}
        self.arms = defaultdict(Counter)
        self.uses = Counter()

    def observe(self,r):
        v = r.get('review') or {}
        if substantive(v.get('coder')) and not r.get('passed'):
            helper = (v.get('split') or {}).get('helper') or r['helper']
            self.latest[r['book'],helper,r['model']] = (r['id'],v['coder'])
        if r.get('arm') in ('pass','cooperate'):
            stats = self.arms[r['cause'],r['arm']]
            stats['wins'] += int(r['improvement']>0)
            stats['tries'] += 1
            if r['arm']=='cooperate':
                self.uses[r['card_id']] += 1

    def assign(self, n, role, model, cause, rng):
        # Hold book, helper, mutation and model fixed before randomizing delivery.
        offers = [(i,text) for (book,helper,author),(i,text) in self.latest.items()
                  if (book,helper)==(n,role) and author!=model and self.uses[i]<4]
        if not offers:
            return 'ordinary',None,None
        i,text = max(offers)
        def sample(arm):
            s = self.arms[cause,arm]
            return rng.betavariate(1+s['wins'],1+s['tries']-s['wins'])
        # Randomized controls remain available even if one arm appears dominant.
        if rng.random()<.30:
            cooperate = rng.random()<.5
        else:
            cooperate = sample('cooperate')>sample('pass')
        return ('cooperate' if cooperate else 'pass'), i, text
