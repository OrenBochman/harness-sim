"""Bounded contract repair. Diagnostics use only candidate AST and enumerated worker signals."""
import ast

import diagnosis as fish
import parser_trial as trial
import recovery

BASIC = '<body><h1>Intro</h1><div class="entry"><p class="headword"><b>Alpha</b> beta</p><p>Meaning</p></div><p><strong>Gamma</strong> Delta</p><dl><dt>First</dt><dd>Thing</dd></dl></body>'
LINKS = '<body><h2><a>Head</a></h2><p><span>Word</span></p><div><div><p>More stuff</p></div></div><p><a>Alpha</a></p><p>Meaning of word</p></body>'
INLINE = LINKS.replace('</a></h2>','</a> Big definition</h2>').replace('</span></p>','</span> explanation</p>')
FIXTURES = {'basic':BASIC,'links':LINKS,'inline':INLINE}
NONE = 'Missing iterable return'
TAG = 'Page Tag instead of integer'
METHOD = 'Page method instead of integer'
CHILD = 'Generator used as sequence'
SELECT = 'Invalid CSS method or arguments'
SIBLING = 'Invalid sibling iterator'
JOIN = 'Nested list passed to join'
GROUPS = {NONE:'Return contract',TAG:'Row serialization',METHOD:'Row serialization',
          CHILD:'BeautifulSoup API',SELECT:'BeautifulSoup API',SIBLING:'BeautifulSoup API',JOIN:'Text normalization'}


def scope_nodes(node):
    for item in ast.iter_child_nodes(node):
        if isinstance(item,(ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef,ast.Lambda)):
            continue
        yield item
        yield from scope_nodes(item)


def classify(code,error,info):
    line = info.get('line',0)
    tree = ast.parse(code)
    extract = next(f for f in tree.body if isinstance(f,ast.FunctionDef) and f.name=='extract')
    label = {'none':NONE,'tag':TAG,'method':METHOD,'list':'Expected list','generator':'Expected generator'}.get(info.get('kind'),error)
    if label==NONE:
        line = extract.end_lineno
    if label in (TAG,METHOD):
        for node in ast.walk(tree):
            if isinstance(node,ast.Tuple) and len(node.elts)==3 and ast.unparse(node.elts[0]) in ('page','page.index'):
                line = node.lineno
                break
    if error=='TypeError' and label==error and line:
        text = code.splitlines()[line-1]
        if '.children' in text:
            label = CHILD
        elif '.siblings(' in text:
            label = SIBLING
        elif '.css_select(' in text or '.select(' in text:
            label = SELECT
        elif '.join(' in text and 'definition_parts' in text:
            label = JOIN
    fn = next((f.name for f in reversed(list(ast.walk(tree))) if isinstance(f,ast.FunctionDef)
               and f.lineno<=line<=f.end_lineno),'extract')
    if label==NONE:
        fn = 'extract'
    if error=='invalid tuple format' and 'page.num' in code:
        label = 'Page num instead of integer'
    return dict(error=error,defect=label,line=line,function=fn)


def patch(code,defect):
    """Apply a narrow correction only for the observed failure class."""
    tree = ast.parse(code)
    fn = next(f for f in tree.body if f.name=='extract')
    changed = False
    if defect==NONE:
        names = {node.targets[0].id for node in fn.body if isinstance(node,ast.Assign)
                 and isinstance(node.targets[0],ast.Name) and isinstance(node.value,ast.List)}
        for node in fn.body:
            if isinstance(node,ast.Assign) and isinstance(node.targets[0],ast.Tuple) and isinstance(node.value,ast.Tuple):
                names.update(a.id for a,b in zip(node.targets[0].elts,node.value.elts)
                             if isinstance(a,ast.Name) and isinstance(b,ast.List))
        # Do not invent an empty result for an unfinished extractor.
        names &= {n.func.value.id for n in ast.walk(fn) if isinstance(n,ast.Call)
                  and isinstance(n.func,ast.Attribute) and n.func.attr=='append' and isinstance(n.func.value,ast.Name)}
        names &= {'rows','results','entries','out','result'}
        if len(names)==1 and not any(isinstance(n,(ast.Return,ast.Yield,ast.YieldFrom)) for n in scope_nodes(fn)):
            fn.body.append(ast.Return(ast.Name(names.pop(),ast.Load())))
            changed = True
    if defect in (TAG,METHOD,'Page num instead of integer'):
        loops = [n for n in fn.body if isinstance(n,ast.For) and ast.unparse(n.iter) in ('pages','enumerate(pages)')]
        if len(loops)==1:
            loop = loops[0]
            if ast.unparse(loop.target)=='page' and ast.unparse(loop.iter)=='pages':
                loop.target = ast.parse('_page_no, page = pair').body[0].targets[0]
                loop.iter = ast.parse('enumerate(pages)',mode='eval').body
            if isinstance(loop.target,ast.Tuple) and len(loop.target.elts)==2 and ast.unparse(loop.target.elts[1])=='page':
                index = ast.unparse(loop.target.elts[0])
                for n in ast.walk(fn):
                    if isinstance(n,ast.Call) and defect=='Page num instead of integer':
                        for j,arg in enumerate(n.args):
                            if ast.unparse(arg)=='page.num':
                                n.args[j]=ast.Name(index,ast.Load())
                                changed=True
                    if isinstance(n,ast.Tuple) and len(n.elts)==3 and isinstance(n.ctx,ast.Load) and ast.unparse(n.elts[0]) in ('page','page.index'):
                        n.elts[0] = ast.Name(index,ast.Load())
                        changed = True
    for n in ast.walk(tree):
        if defect==CHILD:
            obj = n.value if isinstance(n,ast.Subscript) else (n.args[0] if isinstance(n,ast.Call)
                  and isinstance(n.func,ast.Name) and n.func.id=='len' and n.args else None)
            if isinstance(obj,ast.Attribute) and obj.attr=='children':
                obj.attr='contents'
                changed=True
        if not isinstance(n,ast.Call) or not isinstance(n.func,ast.Attribute):
            continue
        if defect==SELECT:
            if n.func.attr=='css_select':
                n.func.attr='select'
                changed=True
            if n.func.attr=='select' and len(n.args)>1 and all(isinstance(a,ast.Constant) and isinstance(a.value,str) for a in n.args):
                n.args=[ast.Constant(', '.join(a.value for a in n.args))]
                changed=True
        if defect==SIBLING and n.func.attr=='siblings' and not n.args and not n.keywords:
            n.func.attr='find_next_siblings'
            changed=True
        if defect==JOIN and ast.unparse(n)=='definition_parts.append(text_content)':
            n.args=[ast.parse("' '.join(text_content)",mode='eval').body]
            changed=True
    if changed:
        candidate,error = recovery.normalize(ast.unparse(ast.fix_missing_locations(tree)))
        return candidate if not error else None


def run(code,pages,contract=None):
    info = {}
    rows = trial.execute(code,pages,diagnostic=info,contract=contract)
    if isinstance(rows,str):
        return None,classify(code,rows,info)
    if not all(isinstance(r,list) and len(r)==3 and type(r[0]) is int and 0<=r[0]<len(pages)
               and all(isinstance(x,str) for x in r[1:]) for r in rows):
        return None,classify(code,'invalid tuple format',info)
    return rows,None


def probe(code,fixture=None):
    pages = [FIXTURES[fixture]]*2 if fixture else list(FIXTURES.values())
    return run(code,pages)


def record(chart,attempt,source,defect,ok,method):
    parent = fish.add(chart,GROUPS.get(defect,'Other execution failures'))
    key = fish.add(chart,defect,parent)
    fish.track(chart,key,attempt,ok,f'#{attempt} {source} {defect} · {method} · '+('verified' if ok else 'unresolved'))
    node = chart['nodes'][key]
    node['sources'] = sorted(set(node.get('sources',[]))|{source})
    node['closed'] = False


def preflight(code,cases,fixture=None):
    pages = [FIXTURES[fixture]]*2 if fixture else list(FIXTURES.values())
    _,fault=run(code,pages,contract='list')
    for case in cases:
        case['after']='unavailable'
    if fault:
        return fault
    for case in cases:
        if case.get('layout'):
            import plan_contract
            case['after']='pass' if plan_contract.execute(case,code) else 'fail'
            if case['after']=='fail':
                return classify(code,'fixture mismatch',{})
            continue
        rows,error=run(code,case['pages'],case.get('contract','list'))
        case['after']='error' if error else 'pass' if rows==case['expected'] else 'fail'
        if error:
            return error
        if case['after']=='fail':
            return classify(code,'fixture mismatch',{})
    return None


def check(code,html,seen,repair,fixture=None,cases=(),*,select_first=False):
    """One deterministic repair and at most one specialist patch, always rechecked."""
    log = []
    used = []
    while True:
        if seen(code):
            return code,'duplicate AST',log
        fault = preflight(code,cases,fixture)
        stage = 'fixture'
        if not fault:
            stage = 'reference'
            rows,fault = run(code,html,'list')
            if not fault:
                return code,rows,log
        event = dict(**fault,stage=stage,fixture=fixture or 'mixed',method='unresolved')
        log.append(event)
        if fault['error'] in ('worker failure','timeout','invalid output'):
            return code,fault['error'],log
        next_code = None
        if len(used)>=2:
            return code,fault['error'],log
        if fault['defect'] not in used and not select_first:
            try:
                next_code = patch(code,fault['defect'])
            except (ValueError,RecursionError,SyntaxError):
                next_code = None
            if next_code:
                event['method']='AST'
                used.append(fault['defect'])
        if not next_code and repair and 'specialist' not in used:
            used.append('specialist')
            event['method']='specialist'
            next_code = repair(code,event)
        if not next_code or next_code==code:
            return code,fault['error'],log
        code = next_code


def apply_edit(code,edit):
    old,new = edit.get('old',''),edit.get('new','')
    if not old.strip() or code.count(old)!=1 or old==new:
        return None
    candidate,error = recovery.normalize(code.replace(old,new,1))
    return candidate if not error else None


def update(chart,row):
    for event in row['solve'].get('runtime',[]):
        if event['stage']=='validation':
            continue
        record(chart,row['id'],f"B{row['book']}",event['defect'],
               event['method']!='unresolved' and not row.get('error'),event['method'])
