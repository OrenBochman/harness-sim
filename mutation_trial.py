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
from meta_memory import read, records
import meta_trial as meta

METRICS = ('precision','recall','definition_f1','exact_f1','quality','exact_entries','passed')
FLIP = {ast.Lt:ast.LtE, ast.LtE:ast.Lt, ast.Gt:ast.GtE, ast.GtE:ast.Gt,
        ast.Eq:ast.NotEq, ast.NotEq:ast.Eq, ast.In:ast.NotIn, ast.NotIn:ast.In,
        ast.Is:ast.IsNot, ast.IsNot:ast.Is}


def changes(node):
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


def plan(code,limit=0):
    tree = ast.parse(code)
    seen = {meta.sim.fingerprint(code)}
    lines = code.splitlines()
    groups = defaultdict(list)

    def walk(node,owner=''):
        if isinstance(node,ast.FunctionDef):
            owner = (owner+'.' if owner else '')+node.name
        if owner:
            for key,new,op in changes(node):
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
        result[str(n)] = dict(winner=name,source=config['sources'][str(n)],code=code,
                              digest=meta.sim.fingerprint(code))
    return dict(study=source.name,limit=limit,books=result)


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
            manifest = prepare(source,args.books,args.limit)
            folder = root/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            folder.mkdir(mode=0o700)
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
            return execute(folder,manifest,report)


def execute(folder,manifest,report):
    plans = {int(n):plan(spec['code'],manifest['limit']) for n,spec in manifest['books'].items()}
    for n,mutants in plans.items():
        spec = manifest['books'][str(n)]
        identity = [m['key'] for m in mutants]
        if spec.get('keys',identity)!=identity or meta.sim.fingerprint(spec['code'])!=spec['digest']:
            raise ValueError(f'Book {n} mutation plan changed · start a new experiment')
        spec['keys'] = identity
    meta.save(folder/'manifest.json',manifest)
    path = folder/'results.jsonl'
    results = list(records(path))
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
