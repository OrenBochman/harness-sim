"""A closed menu of parser edits. The model can select a name, never supply executable text."""
import ast
import copy

import implementation as impl
import recovery

# Different layout families. Each is a separate synthetic book page.
SPECS = [
    ('inline','<body><p><b>Elm</b> Tall tree</p></body>','Elm','Tall tree'),
    ('sibling','<body><p><span><a>Oak</a></span></p><p>Hard wood</p></body>','Oak','Hard wood'),
    ('heading','<body><h2>Ash</h2><p>Pale wood</p></body>','Ash','Pale wood'),
    ('term','<body><dl><dt>Yew</dt><dd>Evergreen</dd></dl></body>','Yew','Evergreen'),
    ('anchor','<body><p><span><a>Pine</a></span> Long needles</p></body>','Pine','Long needles'),
]

def variants(code,defect):
    tree = ast.parse(code)
    fn = next(f for f in tree.body if f.name=='extract')
    edits = {}
    def offer(label,body):
        new = copy.deepcopy(tree)
        next(f for f in new.body if f.name=='extract').body = body
        fixed,error = recovery.normalize(ast.unparse(ast.fix_missing_locations(new)))
        if not error and fixed not in edits.values():
            edits[label] = fixed
    def append(label,text):
        offer(label,fn.body+ast.parse(text).body)

    # Simple contract repairs and a more selective child-iterator correction.
    fixed = impl.patch(code,defect)
    if fixed:
        edits['contract repair'] = fixed
    if defect=='Expected list':
        # Keep generator semantics inside a private helper.
        if not any(isinstance(f,ast.FunctionDef) and f.name=='_iter_entries' for f in tree.body):
            fn.name='_iter_entries'
            tree.body.extend(ast.parse('def extract(pages): return list(_iter_entries(pages))').body)
            edits['materialize iterator']=ast.unparse(tree)
        return edits
    if defect=='fixture mismatch':
        for ret in fn.body:
            if not isinstance(ret,ast.Return) or not isinstance(ret.value,ast.Name):
                continue
            name=ret.value.id
            replacements={
                'remove duplicate rows':f'list(dict.fromkeys(map(tuple,{name})))',
                'normalize spaces':f"[(i,' '.join(w.split()),' '.join(d.split())) for i,w,d in {name}]",
                'trim leading label':f"[(i,w,d.removeprefix(w).lstrip(' :–—')) for i,w,d in {name}]",
                'sort by page':f'sorted({name},key=lambda row:row[0])',
            }
            for label,expr in replacements.items():
                offer(label,[ast.Return(ast.parse(expr,mode='eval').body) if f is ret else f for f in fn.body])
    if defect=='NameError':
        for f in ast.walk(fn):
            if isinstance(f,ast.Return) and isinstance(f.value,ast.Name):
                for item in fn.body:
                    if isinstance(item,ast.Assign) and isinstance(item.value,ast.List) and isinstance(item.targets[0],ast.Name):
                        dest=item.targets[0].id
                        if dest!=f.value.id and f in fn.body:
                            offer('return '+dest,[ast.Return(ast.Name(dest,ast.Load())) if t is f else t for t in fn.body])
    if defect not in (impl.NONE,'fixture mismatch','invalid tuple format','empty extraction'):
        return edits

    nodes = list(impl.scope_nodes(fn))
    # A misplaced driver nested inside parse_page can otherwise recurse forever.
    helpers = {n.name:n for n in fn.body if isinstance(n,ast.FunctionDef)}
    for name,helper in helpers.items():
        for j,node in enumerate(helper.body):
            if (isinstance(node,ast.For) and ast.unparse(node.iter)=='enumerate(pages)' and j
                    and isinstance(helper.body[-1],ast.Return) and isinstance(helper.body[j-1],ast.Assign)
                    and isinstance(helper.body[j-1].value,ast.List)
                    and any(isinstance(t,ast.Call) and isinstance(t.func,ast.Name) and t.func.id==name for t in ast.walk(node))):
                h=copy.deepcopy(helper)
                h.body=h.body[:j-1]+ast.parse('return entries').body
                offer('hoist page driver',[h if f is helper else f for f in fn.body]+helper.body[j-1:])
    # Detect a page -> [(word, definition)] accumulator.
    for n in nodes:
        if (isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='append'
                and isinstance(n.func.value,ast.Subscript) and isinstance(n.func.value.value,ast.Name)
                and n.args and isinstance(n.args[0],ast.Tuple) and len(n.args[0].elts)==2):
            key=n.func.value.value.id
            append('flatten '+key, f'return [(p,w,d) for p,items in {key}.items() for w,d in items]')
        if (isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr in ('append','extend')
                and isinstance(n.func.value,ast.Name) and n.args and (n.func.attr=='extend' or
                isinstance(n.args[0],ast.Tuple) and len(n.args[0].elts)==3)):
            key=n.func.value.id
            append('return '+key,'return '+key)
    if any(isinstance(n,(ast.Return,ast.Yield,ast.YieldFrom)) for n in nodes):
        return edits
    if 'parse_page' in helpers and len(helpers['parse_page'].args.args)==2:
        append('emit grouped pages',"""out=[]
for i,page in enumerate(pages):
    for word,group in parse_page(i,page):
        text='\\n\\n'.join(' '.join(t.get_text().split()) for t in group[1:])
        if word and text: out.append((i,word,text))
return out""")
    # Finish an incomplete outer function with a driver using existing helpers when possible.
    for name in ('headword','get_headword_text','is_headword_candidate'):
        if name in helpers and len(helpers[name].args.args)==1:
            append('drive '+name,f"""out=[]
for i,page in enumerate(pages):
    for label in page.select('dt,h1,h2,h3,b,strong,a'):
        word={name}(label)
        if not isinstance(word,str) or not word: continue
        block=label.find_parent(['p','li']) or label
        text=' '.join(block.get_text(' ',strip=True).split())
        text=text.removeprefix(word).lstrip(' :–—')
        following=block.find_next_sibling(['p','dd'])
        if not text and following: text=' '.join(following.get_text().split())
        if text: out.append((i,word,text))
return out""")
    # Preserve the existing prefix and append a bounded traversal. Mark this as a
    # completion, not evidence that the original partial loop was functioning.
    for label,selector in [('finish inline labels','p > b,p > strong,p a,li > b'),
                           ('finish heading groups','h1,h2,h3,dt'),
                           ('finish mixed groups','h1,h2,h3,dt,p > b,p > strong,p a,li > b')]:
        append(label,f"""_out=[]
for _i,_body in enumerate(pages):
    for _label in _body.select({selector!r}):
        _word=' '.join(_label.get_text().split())
        _block=_label.find_parent(['p','li']) or _label
        _text=' '.join(_block.get_text(' ', strip=True).split()).removeprefix(_word).lstrip(' :–—')
        _next=_block.find_next_sibling()
        if not _text and _next and _next.name in ('dd','p') and not _next.select_one('b,strong,a'):
            _text=' '.join(_next.get_text().split())
        if _word and _text: _out.append((_i,_word,_text))
return _out""")
    return edits


def screen(code,defect,cases=(),seen=lambda _:False):
    options = {}
    tests = []
    for label,candidate in list(variants(code,defect).items())[:7]:
        if seen(candidate):
            continue
        rows,fault = impl.run(candidate,[s[1] for s in SPECS],'list')
        hits = [s[0] for i,s in enumerate(SPECS) if [i,s[2],s[3]] in (rows or [])]
        passed = not fault and all(impl.run(candidate,c['pages'],c.get('contract','list'))[0]==c['expected'] for c in cases if c.get('layout')!='rows')
        tests.append(dict(name=label,matched=hits,valid=passed,count=len(rows or [])))
        if passed and (hits or cases or defect!=impl.NONE):
            options[label]=candidate
    return options,tests


def choose(options,tests,ask,context):
    names=list(options)
    if not names:
        return None
    evidence = '\n'.join(f"{t['name']} matched {','.join(t['matched']) or 'none'} ({t['count']} rows)"
                         for t in tests if t['name'] in options)
    prompt = ('Choose one tested AST transformation. Prefer correct coverage of the relevant layouts. '
              'If scores tie prefer a local repair preserving original behavior. '
              'A finish transformation adds a generic traversal.\n'+context+'\n'+evidence)
    return ask(prompt,names)
