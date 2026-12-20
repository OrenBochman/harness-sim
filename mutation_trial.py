"""Independent, local one-site interventions on saved winning parsers."""
import ast
from collections import defaultdict
from datetime import datetime
import fcntl
import json
import os
from time import monotonic

import dashboard
import learning
import structural
from meta_memory import read, records
import meta_trial as meta

METRICS = ('precision','recall','definition_f1','exact_f1','quality','exact_entries','passed')
FLIP = {ast.Lt:ast.LtE, ast.LtE:ast.Lt, ast.Gt:ast.GtE, ast.GtE:ast.Gt,
        ast.Eq:ast.NotEq, ast.NotEq:ast.Eq, ast.In:ast.NotIn, ast.NotIn:ast.In,
        ast.Is:ast.IsNot, ast.IsNot:ast.Is}


def singleton_selectors(function):
    """Follow local names and concatenation only within selector arguments."""
    bindings = defaultdict(list)
    def collect(node):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda,ast.ClassDef)):
            return
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name):
                    bindings[target.id].append(node.value)
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr in (
                'find','find_all','find_parent','find_parents'):
            pending.extend(node.args[:1])
            pending.extend(k.value for k in node.keywords if k.arg=='name')
        for child in ast.iter_child_nodes(node):
            collect(child)
    pending = []
    for stmt in function.body:
        collect(stmt)
    seen = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if isinstance(node,ast.Name) and len(bindings[node.id])==1:
            pending.extend(bindings[node.id])
        elif isinstance(node,ast.BinOp) and isinstance(node.op,ast.Add):
            pending.extend((node.left,node.right))
        elif isinstance(node,(ast.List,ast.Tuple)) and len(node.elts)==1:
            tag = node.elts[0]
            if isinstance(tag,ast.Constant) and isinstance(tag.value,str):
                yield node


def changes(node,singletons=()):
    """Yield field, replacement, operator. Only one field changes at a time."""
    if isinstance(node,(ast.If,ast.IfExp)):
        for value in (False,True):
            yield 'test',ast.Constant(value),f'condition → {value}'
    if isinstance(node,ast.BoolOp):
        op = ast.And if isinstance(node.op,ast.Or) else ast.Or
        yield 'op',op(),'switch and/or'
    if isinstance(node,ast.Compare):
        for j,old in enumerate(node.ops):
            if type(old) in FLIP:
                ops = node.ops.copy()
                ops[j] = FLIP[type(old)]()
                yield 'ops',ops,f'{type(old).__name__} → {type(ops[j]).__name__}'
    if isinstance(node,ast.Constant):
        if type(node.value) is bool:
            yield 'value',not node.value,'flip Boolean'
        if type(node.value) is int and 0<=node.value<100:
            for d in (-1,1):
                yield 'value',node.value+d,f'offset {d:+d}'
        if isinstance(node.value,str) and node.value in (' ','\n','\n\n',''):
            for v in ('',' ','\n\n'):
                if v!=node.value:
                    yield 'value',v,f'separator → {v!r}'
    if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute):
        if node.func.attr in ('strip','lstrip','rstrip') and node.args:
            yield 'args',[],'use default whitespace'
        if node.func.attr in ('find','find_all') and node.args:
            arg = node.args[0]
            if isinstance(arg,ast.Constant) and isinstance(arg.value,str):
                yield 'args',[ast.Constant(True),*node.args[1:]],'match any tag'
    if node in singletons:
        tag = node.elts[0].value
        yield 'elts',[],'omit selector '+(tag if tag in structural.TAGS else '1')
    if isinstance(node,(ast.List,ast.Tuple)) and len(node.elts)>1 and all(
            isinstance(x,ast.Constant) and isinstance(x.value,str) for x in node.elts):
        for j in range(len(node.elts)):
            yield 'elts',node.elts[:j]+node.elts[j+1:],f'omit selector {j+1}'
    if isinstance(node,ast.Expr) and isinstance(node.value,ast.Call):
        f = node.value.func
        if isinstance(f,ast.Attribute) and f.attr in ('add','append','extend'):
            yield 'value',ast.Constant(None),f'skip {f.attr}'
    if isinstance(node,ast.Return) and node.value is not None:
        for constant in (False,True,''):
            yield 'value',ast.Constant(constant),f'return {constant!r}'


def plan(code,limit=0,*,include_singletons=True):
    tree = ast.parse(code)
    seen = {meta.sim.fingerprint(code)}
    lines = code.splitlines()
    groups = defaultdict(list)
    singletons = {n for f in ast.walk(tree) if isinstance(f,ast.FunctionDef) for n in singleton_selectors(f)} if include_singletons else set()

    def walk(node,owner=''):
        if isinstance(node,ast.FunctionDef):
            owner = (owner+'.' if owner else '')+node.name
        if owner:
            for key,new,op in changes(node,singletons):
                if isinstance(node,ast.Return):
                    if owner in ('extract','blocks') or owner.endswith('.emit'):
                        continue
                    if owner.startswith('accept_') != isinstance(new.value,bool):
                        continue
                old = getattr(node,key)
                try:
                    setattr(node,key,new)
                    mutant = ast.unparse(tree)
                finally:
                    setattr(node,key,old)
                digest = meta.sim.fingerprint(mutant)
                if digest in seen:
                    continue
                seen.add(digest)
                groups[owner].append(dict(helper=owner,line=node.lineno,
                                          column=node.col_offset+1,op=op,key=digest,code=mutant,
                                          line_text=lines[node.lineno-1].strip()[:160]))
        for child in ast.iter_child_nodes(node):
            walk(child,owner)
    walk(tree)
    # A short smoke test samples multiple helpers rather than the first function only.
    ordered = [group[i] for i in range(max(map(len,groups.values()),default=0))
               for group in groups.values() if i<len(group)]
    return ordered[:limit or None]


def pinned_plan(spec,limit):
    """Preserve pre-singleton experiments for resume and test generation."""
    mutants = plan(spec['code'],limit)
    if 'keys' in spec and spec['keys']!=[m['key'] for m in mutants]:
        legacy = plan(spec['code'],limit,include_singletons=False)
        if spec['keys']==[m['key'] for m in legacy]:
            return legacy
    return mutants


def measure(code,task):
    start = monotonic()
    score,checks = meta.evaluate(code,task)
    elapsed = round(monotonic()-start,4)
    if 'error' in score:
        return dict(error=score['error'],seconds=elapsed)
    score['quality'] = learning.quality(score)
    return dict(values={k:score[k] for k in METRICS},checks=checks,seconds=elapsed)


def prepare(source,books,limit):
    config = json.loads(read(source/'run.json'))
    winners = json.loads(read(source/'progress.json'))['winners']
    selected = sorted(set(map(int,books.split(','))))
    result = {}
    for n in selected:
        w = winners.get(str(n))
        if not w:
            raise ValueError(f'Book {n} has no saved winner')
        name = f"{int(w['id'])}.code.txt" if 'id' in w else f'replay-{n}.txt'
        code = read(source/name)
        if not code:
            raise ValueError(f'Book {n} is missing its winning parser')
        if n == 14:
            import refactor14
            saved = refactor14.verified(source,config['sources'][str(n)],code)
            if saved:
                name,code = 'refactor-14.json',saved['code']
        result[str(n)] = dict(winner=name,source=config['sources'][str(n)],code=code,
                              digest=meta.sim.fingerprint(code))
    return dict(study=source.name,limit=limit,books=result)


def reuse(root,folder,manifest):
    """Seed a new run only with complete, exactly matched per-book experiments."""
    remaining=set(manifest['books'])
    baseline={}
    rows=[]
    for prior in sorted(root.iterdir(),reverse=True):
        if not remaining:
            break
        if prior==folder or prior.is_symlink() or not prior.is_dir():
            continue
        try:
            snap=json.loads(read(prior/'snapshot.json') or '{}')
            if snap.get('status')!='Complete' or snap.get('study')!=manifest['study']:
                continue
            old=json.loads(read(prior/'manifest.json'))
            if old['study']!=manifest['study'] or old['limit'] or snap['name']!=prior.name:
                continue
            for n in sorted(remaining.intersection(old['books'])):
                spec=manifest['books'][n]
                prev=old['books'][n]
                if any(prev[k]!=v for k,v in spec.items()):
                    continue
                keys=[t['key'] for t in plan(spec['code'])]
                base=snap['baseline'][n]
                if keys!=prev['keys'] or not base['values']['passed'] or base['winner']!=spec['winner']:
                    continue
                saved=[r for r in snap['rows'] if r['book']==int(n)]
                if len(saved)!=len(keys) or {r['key'] for r in saved}!=set(keys):
                    continue
                if any(r.get('error') in ('timeout','worker failure','invalid output') for r in saved):
                    continue
                baseline[n]=base
                rows.extend(dict(r,reused_from=prior.name) for r in saved)
                remaining.remove(n)
        except (ValueError,KeyError,AttributeError,TypeError,OSError):
            continue
    if rows:
        meta.save(folder/'snapshot.json',dict(status='Preparing',baseline=baseline))
        with (folder/'results.jsonl').open('x') as out:
            for row in rows:
                print(json.dumps(row),file=out)
    return len(rows)


def run(args):
    root = dashboard.ROOT/'mutations'
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (root/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.resume:
            folder = (root/'latest').resolve()
            if folder.parent!=root.resolve() or not read(folder/'manifest.json'):
                raise ValueError('No saved mutation experiment')
            manifest = json.loads(read(folder/'manifest.json'))
        else:
            source = (dashboard.ROOT/'meta-latest').resolve()
            if source.parent!=dashboard.ROOT.resolve() or not read(source/'progress.json'):
                raise ValueError('No saved meta study')
            books=args.books
            if getattr(args,'refresh',False):
                books=','.join(json.loads(read(source/'progress.json'))['winners'])
                if not books:
                    raise ValueError('No saved winners')
            manifest = prepare(source,books,args.limit)
            folder = root/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            folder.mkdir(mode=0o700)
            if getattr(args,'refresh',False):
                manifest['reused']=reuse(root,folder,manifest)
            meta.save(folder/'manifest.json',manifest)
            link = root/('.'+folder.name)
            link.symlink_to(folder.name)
            link.replace(root/'latest')
        with (folder/'run.log').open('a',buffering=1) as log:
            def report(message):
                line = f'{datetime.now():%H:%M:%S}  {message}'
                print(line,flush=True)
                print(line,file=log)
            report(f'Mutations · {folder} · Ctrl-C to pause')
            if 'reused' in manifest:
                report(f"Refresh · {manifest['reused']} measurements reused")
            return execute(folder,manifest,report)


class Sensitivity:
    """Value of changing the next probe location after observing a mutation."""
    def __init__(self, plans):
        self.counts = {n:{m['helper']:defaultdict(int) for m in plan}
                       for n,plan in plans.items()}

    def observe(self, row):
        if 'delta' not in row:
            return None
        helpers = self.counts[row['book']]
        counts = helpers[row['helper']]
        gains = {}
        for metric in ('precision','recall','definition_f1','exact_f1'):
            rates = {role:(1+c[metric])/(2+c['n']) for role,c in helpers.items()}
            best = max(rates.values())
            tied = [role for role,v in rates.items() if v==best]
            counts[metric] += int(bool(row['delta'][metric]))
            rates[row['helper']] = (1+counts[metric])/(3+counts['n'])
            # Prior ties represent uniform random selection among equal actions.
            gains[metric] = max(0.,max(rates.values())-sum(rates[k] for k in tied)/len(tied))
        counts['n'] += 1
        row['decision_gain'] = gains
        return sum(gains.values())/len(gains)


def execute(folder,manifest,report):
    plans = {int(n):pinned_plan(spec,manifest['limit']) for n,spec in manifest['books'].items()}
    for n,mutants in plans.items():
        spec = manifest['books'][str(n)]
        identity = [m['key'] for m in mutants]
        if spec.get('keys',identity)!=identity or meta.sim.fingerprint(spec['code'])!=spec['digest']:
            raise ValueError(f'Book {n} mutation plan changed · start a new experiment')
        spec['keys'] = identity
    meta.save(folder/'manifest.json',manifest)
    path = folder/'results.jsonl'
    results = list(records(path))
    sensitivity = Sensitivity(plans)
    for r in results:
        r['diagnostic_gain'] = sensitivity.observe(r)
    done = {(r['book'],r['key']) for r in results}
    saved = json.loads(read(folder/'snapshot.json') or '{}')
    state = dict(name=folder.name,study=manifest['study'],status='Running',pid=os.getpid(),
                 total=sum(map(len,plans.values())),rows=results,baseline=saved.get('baseline',{}))

    def publish():
        meta.save(folder/'snapshot.json',state)

    try:
        publish()
        with path.open('a+',buffering=1) as output:
            if output.tell():
                output.seek(output.tell()-1)
                if output.read(1)!='\n':
                    output.seek(0,2)
                    output.write('\n')
            for book,mutants in plans.items():
                spec = manifest['books'][str(book)]
                if not mutants:
                    raise ValueError(f'Book {book} has no eligible mutations')
                todo = [m for m in mutants if (book,m['key']) not in done]
                if not todo:
                    continue
                report(f'Book {book} · checking {spec["winner"]} · {len(todo)} mutations pending')
                pages,expected = meta.load_book(book,spec['source'])
                html = ['<body>'+p.decode_contents()+'</body>' for p in pages]
                del pages
                task = html,expected,meta.sim.words(expected)
                baseline = measure(spec['code'],task)
                if not baseline.get('values',{}).get('passed'):
                    raise ValueError(f'Book {book} winner no longer passes · check reference and worker')
                state['baseline'][str(book)] = dict(winner=spec['winner'],**baseline)
                publish()
                for mutation in todo:
                    result = measure(mutation['code'],task)
                    entry = dict(book=book,**{k:v for k,v in mutation.items() if k!='code'},**result)
                    if 'values' in result:
                        entry['delta'] = {k:result['values'][k]-baseline['values'][k] for k in METRICS}
                        outcome = f"exact Δ {entry['delta']['exact_entries']:+d} · quality Δ {entry['delta']['quality']:+.6f}"
                    else:
                        outcome = result['error']
                    entry.update(engineering_gain=0,diagnostic_gain=sensitivity.observe(entry),
                                 cost=dict(seconds=result['seconds'],executions=1,
                                           prompt_tokens=0,generated_tokens=0))
                    print(json.dumps(entry),file=output,flush=True)
                    results.append(entry)
                    publish()
                    report(f"{len(results)}/{state['total']} · B{book} {entry['helper']} L{entry['line']} · "
                           f"{entry['op']} · {outcome} · {entry['seconds']:.2f}s")
                del task,html,expected
        state['status'] = 'Complete'
        report(f'Complete · {len(results)} interventions · {sum("error" in r for r in results)} errors')
    except KeyboardInterrupt:
        state['status'] = 'Paused'
        report('Paused · ./experiment mutate --resume')
    except Exception:
        state['status'] = 'Stopped'
        report('Stopped · verify winner, pinned reference and worker before resuming')
        raise
    finally:
        publish()
    return 0
