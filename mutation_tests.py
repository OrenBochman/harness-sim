"""One-step test selection on synthetic inputs. Never load book data."""
from collections import Counter
import fcntl
import hashlib
import json
from time import monotonic

import dashboard
from meta_memory import read, records
import mutation_trial as mutations
import parser_trial as worker
import sim_trial as sim

DUPLICATE = '<body><p></p><p><a>Alpha</a></p><p></p><p>One</p></body>'
SEED = [DUPLICATE, DUPLICATE, '<body></body>']


def kg(wins, attempts, alternative):
    """Beta(1,1), one observation, utility of best next test family."""
    a,n = wins+1,attempts+2
    mean = a/n
    after = mean*max((a+1)/(n+1),alternative)+(1-mean)*max(a/(n+1),alternative)
    return max(0.,after-max(mean,alternative))


def family(m):
    return m['book'],m['helper']


def select(pool, history):
    wins, attempts, seconds, tries = Counter(),Counter(),Counter(),Counter()
    for r in history:
        tries[r['book'],r['key']] += 1
        if r['model']=='seed' or r['diagnostic_gain'] is None:
            continue
        k = family(r)
        wins[k] += r['diagnostic_gain']
        attempts[k] += 1
        seconds[k] += r['cost']['seconds']
    means = {family(m):(1+wins[family(m)])/(2+attempts[family(m)]) for m in pool}
    def rank(m):
        k = family(m)
        alt = max((v for j,v in means.items() if j!=k),default=0.)
        gain = kg(wins[k],attempts[k],alt)
        duration = (seconds[k]+20)/(attempts[k]+2)
        return gain/duration, -tries[m['book'],m['key']], means[k]/duration
    best = max(pool,key=rank)
    return best,rank(best)[0]


SCHEMA = dict(type='object',properties=dict(pages=dict(type='array',minItems=3,maxItems=6,
              items=dict(type='string'))),required=['pages'],additionalProperties=False)


def pages_from(answer):
    raw = answer.strip()
    fence = chr(96)*3
    if raw.startswith(fence) and raw.endswith(fence):
        raw = raw.partition('\n')[2][:-3]
    if len(raw)>5000:
        return None
    try:
        pages = json.loads(raw)
    except (ValueError,RecursionError):
        return None
    if isinstance(pages,dict):
        pages = pages.get('pages')
    if isinstance(pages,list) and 1<=len(pages)<=6 and all(isinstance(s,str) for s in pages):
        pages = [s.strip() for s in pages]
        if any(not s or '<' not in s or '>' not in s or '\x00' in s for s in pages):
            return None
        pages = [s if '<body' in s.lower() else '<body>'+s+'</body>' for s in pages]
    if isinstance(pages,list) and 1<=len(pages)<=6 and all(
            isinstance(s,str) and len(s)<=1000 and s.lower().startswith('<body>') and
            s.lower().endswith('</body>') for s in pages):
        return pages


def prompt(original, m):
    return ('Create a tiny distinguishing input for two Python EPUB parsers. Return ONLY '
            'a JSON object with key "pages" containing 3-6 short HTML strings wrapped in <body>...</body>. '
            'Use invented text. No scripts, URLs or tools. Target '+m['helper']+' '
            +m['op']+' at line '+str(m['line'])+': '+m['line_text']+
            '\nOriginal:\n'+original+'\nMutant:\n'+m['code'])


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def evaluate(original, mutant, pages, oracle):
    outputs = [worker.execute(code,pages) for code in
               ([original,mutant,oracle] if oracle else [original,mutant])]
    if any(isinstance(v,str) and v in ('worker failure','timeout') for v in outputs):
        return 'worker unavailable',None,{}
    a,b = outputs[:2]
    hashes = dict(zip(('winner','mutant','oracle'),map(digest,outputs)))
    if oracle and not isinstance(outputs[2],list):
        return 'oracle error',None,hashes
    if not isinstance(a,list):
        return 'winner error',None,hashes
    if oracle and a!=outputs[2]:
        return ('winner regression' if b==outputs[2] else 'both disagree'),1,hashes
    if a==b:
        return 'survived',0,hashes
    return ('oracle kill' if oracle else 'characterization'),1,hashes


def load(folder):
    manifest = json.loads(read(folder/'manifest.json') or '{}')
    if json.loads(read(folder/'snapshot.json') or '{}').get('status')!='Complete':
        raise ValueError('Finish a mutation run first')
    study = folder.parent.parent/manifest['study']
    if study.resolve().parent!=folder.parent.parent:
        raise ValueError('Invalid study')
    winners, oracles, pool = {},{},[]
    survived = {(r['book'],r['key']) for r in records(folder/'results.jsonl')
                if r.get('values',{}).get('passed')}
    for book,spec in manifest['books'].items():
        n = int(book)
        code = spec['code']
        if sim.fingerprint(code)!=spec['digest']:
            raise ValueError('Changed winner')
        winners[n] = code
        if n==14 and spec['winner']=='refactor-14.json':
            oracle = read(study/'replay-14.txt')
            saved = json.loads(read(study/'refactor-14.json') or '{}')
            if (oracle and saved.get('original')==sim.fingerprint(oracle)
                    and saved.get('source')==spec['source']):
                oracles[n] = oracle
        plan = mutations.pinned_plan(spec,manifest['limit'])
        if [m['key'] for m in plan]!=spec['keys']:
            raise ValueError('Mutation plan changed')
        pool.extend(dict(m,book=n) for m in plan if (n,m['key']) in survived)
    return winners,oracles,pool


def regressions(study, original):
    """Only tests with an independent replay result can gate promotion."""
    fingerprint = sim.fingerprint(original)
    cases = {digest(SEED): SEED}
    for folder in sorted((study.parent/'mutations').glob('*')):
        if folder.is_symlink() or not (folder/'testgen.jsonl').is_file():
            continue
        if json.loads(read(folder/'manifest.json') or '{}').get('study')!=study.name:
            continue
        for r in records(folder/'testgen.jsonl'):
            if (r.get('book')==14 and r.get('oracle')==fingerprint and r.get('diagnostic_gain')
                    and pages_from(json.dumps(r['pages'])) and digest(r['pages'])==r['case']):
                cases[r['case']] = r['pages']
    return cases


def run(args):
    root = (dashboard.ROOT/'mutations').resolve()
    folder = (root/'latest').resolve()
    if folder.parent!=root:
        raise ValueError('No mutation run')
    winners,oracles,pool = load(folder)
    path = folder/'testgen.jsonl'
    print(f'Test ledger {path} · {len(pool)} survivors · oracle books {list(oracles)}',flush=True)
    with path.open('a+',buffering=1) as out:
        fcntl.flock(out,fcntl.LOCK_EX|fcntl.LOCK_NB)
        out.seek(0)
        if out.read()[-1:] not in ('','\n'):
            out.write('\n')
        history = list(records(path))
        if getattr(args,'replay',False):
            mutants = {(m['book'],m['key']):m['code'] for m in pool}
            checked = 0
            for r in history:
                if not r['diagnostic_gain']:
                    continue
                n = r['book']
                if digest(r['pages'])!=r['case'] or not pages_from(json.dumps(r['pages'])):
                    raise ValueError('Modified synthetic case')
                status,_,hashes = evaluate(winners[n],mutants[n,r['key']],r['pages'],oracles.get(n))
                if hashes!=r['hashes'] or status!=r['status']:
                    raise ValueError(f"B{n} · {r['case'][:10]} · replay mismatch · {status}")
                checked += 1
            print(f'{checked} synthetic cases reproduced')
            return 0
        defects = {(r['book'],r['case']) for r in history if r['status'] in
                   ('winner regression','both disagree')}
        done = {(r['book'],r['key']) for r in history if r['diagnostic_gain']}
        seen = {(r['book'],r['key'],r['case']) for r in history if r['case'] and r['diagnostic_gain'] is not None}
        pool = [m for m in pool if (m['book'],m['key']) not in done]
        seed = next((m for m in pool if m['book']==14 and m['helper']=='accept_entry'
                     and m['op']=='NotEq → Eq'),None)
        if any(r['model']=='seed' and r['diagnostic_gain'] is not None for r in history):
            seed = None
        for i in range(args.attempts+int(seed is not None)):
            if not pool:
                break
            started = monotonic()
            usage = {}
            if seed is not None:
                m,rate,pages,model = seed,0.,SEED,'seed'
                seed = None
            else:
                m,rate = select(pool,history)
                model = sim.MODEL_SETS[args.model][0]
                answer,usage = sim.generate(model,prompt(winners[m['book']],m),
                                          21000+len(history),.55,500,schema=SCHEMA)
                pages = pages_from(answer)
            n,key = m['book'],m['key']
            case = digest(pages) if pages else None
            oracle = oracles.get(n)
            executions = 0
            hashes = {}
            if not pages:
                status,gain = 'invalid fixture',0
            elif (n,key,case) in seen:
                status,gain = 'repeat fixture',0
            else:
                status,gain,hashes = evaluate(winners[n],m['code'],pages,oracle)
                executions = 3 if oracle else 2
                if gain is not None:
                    seen.add((n,key,case))
            if status in ('winner regression','both disagree'):
                if (n,case) in defects:
                    gain = 0
                defects.add((n,case))
            row = dict(book=n,key=key,helper=m['helper'],op=m['op'],model=model,
                       status=status,engineering_gain=0,diagnostic_gain=gain,
                       kg_per_second=rate,case=case,pages=pages,hashes=hashes,
                       oracle=sim.fingerprint(oracle) if oracle else None,
                       cost=dict(seconds=round(monotonic()-started,4),executions=executions,
                                 prompt_tokens=usage.get('prompt_eval_count') or 0,
                                 generated_tokens=usage.get('eval_count') or 0))
            if not pages:
                row.update(invalid_answer=answer[:5000],stop=usage.get('done_reason'))
            print(json.dumps(row),file=out)
            print(f"B{n} {m['helper']} · {status} · KG/s {rate:.5g} · {row['cost']}",flush=True)
            history.append(row)
            if status=='worker unavailable':
                raise ValueError('Isolated worker failed or timed out')
            if gain:
                pool.remove(m)
    return 0
