"""Static recovery of focused proposals. Never execute outside the isolated worker."""
import ast
import re
from collections import Counter
from meta_memory import read,records
import sim_trial as sim


def normalize(text):
    code,_ = sim.candidate(text)
    code = re.sub(r'^\x60{3}(?:python|py)?[ \t]*\n','',code,flags=re.I).strip()
    code,_ = sim.fix_joins(code)
    try:
        tree = ast.parse(code)
        keep = []
        for node in tree.body:
            if isinstance(node,ast.Import) and all(
                    a.name in ('re','bs4') and not a.asname for a in node.names):
                continue
            if (isinstance(node,ast.ImportFrom) and node.module=='bs4' and node.level==0
                    and all(a.name in ('BeautifulSoup','Tag') and not a.asname for a in node.names)):
                continue
            if not isinstance(node,ast.FunctionDef):
                return code,'unsupported top-level '+type(node).__name__
            keep.append(node)
        if not any(f.name=='extract' and len(f.args.args)==1 for f in keep):
            return code,'missing extract(pages)'
        if len(keep)!=len(tree.body):
            tree.body = keep
            code = ast.unparse(tree)
        compile(code,'<candidate>','exec')
        return code,None
    except (SyntaxError,ValueError,RecursionError,OverflowError) as e:
        return code,f'{type(e).__name__} line {getattr(e,"lineno",0)}'


def rejected(folder):
    seen,done,pending = set(),set(),[]
    for row in records(folder/'scores.jsonl'):
        card = row.get('solve') or {}
        if card.get('replay_of'):
            done.add(card['replay_of'])
        if card and row.get('error')=='invalid parser':
            pending.append(row)
        elif not row.get('error'):
            seen.add((row['book'],row.get('sha256')))
    for row in sorted(pending,key=lambda r:r['book']):
        if row['id'] in done:
            continue
        code,error = normalize(read(folder/f"{row['id']}.code.txt"))
        key = row['book'],sim.fingerprint(code)
        if not error:
            if key in seen:
                error = 'duplicate AST'
            seen.add(key)
        yield row,code,error


if __name__=='__main__':
    import json
    import tempfile
    from pathlib import Path
    import parser_trial
    folder = Path('experiments/runs/meta-latest')
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        fixture = Path(tmp)/'sample.html'
        fixture.write_text('<body><div><p>Alpha</p><p>Example</p></div><p><b>Beta</b> Next</p></body>')
        for row,code,error in rejected(folder):
            if not error:
                rows = parser_trial.execute(code,[fixture.read_text()])
                error = parser_trial.score(rows,[(0,'Alpha','Example')],1).get('error')
            results.append(dict(source=row['id'],book=row['book'],status=error or 'valid rows'))
    path = folder/'issues'/'synthetic-replay.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(results,indent=2))
    print(len(results),Counter(x['status'] for x in results))
