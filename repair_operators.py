"""Bounded, composable structural repairs. Only enum values cross the planner boundary."""
import ast
import json

import focused_patch as fp

VERSION = 1
TRANSFORMS=dict([('remove soft hyphen',r"d.replace('\xad','')"),
                ('remove zero width',r"d.replace('\u200b','').replace('\ufeff','')"),
                ('nonbreaking space',r"d.replace('\xa0',' ')"),
                ('tight punctuation',r"re.sub(r' +([,.;:!?])',r'\1',d)"),
                ('join paragraphs',r"d.replace('\n\n',' ')"),
                ('trim paragraphs',r"'\n\n'.join(x.strip() for x in d.split('\n\n') if x.strip())")])
TEXT_FIELDS=dict(first=list(TRANSFORMS),second=list(TRANSFORMS),scope=['all','multiline','single line'])


def inside(lab):
    return any(p['failure'].get('inside') or p['failure'].get('fragments') for p in lab['pairs'])


def fields(local,lab):
    gap=any(isinstance(c['difference'],dict) and
            c['difference']['paragraphs'][0]>c['difference']['paragraphs'][1] for c in local.evidence)
    if 'headword' in local.functions and (lab['defect'] in ('boundary','extras','coverage')
            or (gap and inside(lab))):
        return FIELDS
    return TEXT_FIELDS

MARKS = {'bold': ['strong','b'], 'link': ['a'], 'inline': ['strong','b','a','span','em','i'],
         'label': ['strong','b','a'], 'span': ['span']}
GUARDS = {
    'internal': 'not block.get_text().lstrip().startswith(mark.get_text().strip())',
    'nested': 'mark.parent is not block',
    'linked': "mark.has_attr('href')",
    'empty': 'not mark.get_text(strip=True)',
    'multiple': 'len(block.find_all(tags)) > 1',
    'mixed': "bool(block.find(['em','i']))",
    'previous_style': "bool(prev and style and prev.get('class') == style)",
    'body_style': "bool(style and tuple(style) in unmarked)",
    'minority_style': 'bool(style and counts and counts.get(tuple(style),0) < peak)',
    'standalone': 'block.get_text(strip=True) == mark.get_text(strip=True)',
}
FIELDS = dict(marker=list(MARKS), first=list(GUARDS), second=list(GUARDS), combine=['and','or'])


def valid(recipe):
    return isinstance(recipe,dict) and any(
        set(recipe)==set(fields) and recipe['first']!=recipe['second'] and
        all(recipe[k] in v for k,v in fields.items()) for fields in (FIELDS,TEXT_FIELDS))


def fresh_pairs(fields,lab):
    # variants() already expands both orders or both Boolean connectives.
    # Changing the marker alone does not count as a new hypothesis.
    from itertools import combinations
    used={frozenset((r['first'],r['second'])) for r in lab.get('recipes',[]) if valid(r)}
    return [(a,b) for a,b in combinations(fields['first'],2) if frozenset((a,b)) not in used]


def prompt(local,lab):
    task=('Design a NEW reusable false-boundary rule. Suppress a headword when a marker '
            'matches two structural predicates joined with and/or. Preserve real entries. '
            'body_style means the class also occurs without a marker. minority_style means '
            'a less frequent class among marked siblings. internal means text precedes the marker. ')
    if fields(local,lab)==TEXT_FIELDS:
        task='Compose two distinct definition normalization operations and a scope for a new reusable mutation. '
    return (task+
            'Use the anonymous failed/control paths and avoid previous rules. '
            +json.dumps(local.evidence[:2])[:700]+' '+json.dumps(lab['pairs'][:1])[:950]+
            ' Avoid these combinations '+json.dumps([[r['first'],r['second']] for r in lab.get('recipes',[])[-6:]])+
            ' Previous '+json.dumps([t['name'] for t in lab['trials'][-12:]])[:460])


def suppress(local,marker,conditions,combine='and'):
    fn=local.functions.get('headword')
    if not fn or ast.unparse(fn.args)!='block' or fn.decorator_list:
        return
    # Separate helper avoids changing variable bindings inside the original function.
    name='_is_continuation'
    while name in local.functions:
        name+='_'
    setup=''
    if 'previous_style' in conditions:
        setup+='    prev = block.find_previous_sibling(block.name)\n'
    if {'body_style','minority_style'}.intersection(conditions):
        # One index for the most recent sibling group. The isolated worker
        # compiles a fresh parser for each execution.
        setup+=f"""    cached = getattr({name}, '_index', None)
    if cached is None or cached[0] is not block.parent or cached[1] != block.name:
        counts, unmarked = {{}}, set()
        peers = block.parent.find_all(block.name, recursive=False) if block.parent else []
        for sibling in peers:
            key = tuple(sibling.get('class', []))
            if sibling.find(tags):
                counts[key] = counts.get(key, 0) + 1
            else:
                unmarked.add(key)
        cached = (block.parent, block.name, counts, unmarked, max(counts.values(), default=0))
        {name}._index = cached
    counts, unmarked, peak = cached[2:]
"""
    expression=(' '+combine+' ').join('('+GUARDS[c]+')' for c in sorted(conditions))
    rule=f'''def {name}(block):
    tags = {MARKS[marker]!r}
    mark = block.find(tags)
    if not mark:
        return False
    style = block.get('class')
{setup}    return {expression}
'''
    tree=ast.parse(ast.get_source_segment(local.old,fn)).body[0]
    tree.body.insert(0,ast.parse(f"if {name}(block): return ''").body[0])
    code=fp.patch(local.old,'headword',ast.unparse(tree))
    if code:
        return code+'\n\n'+rule


def variants(local,recipe,wrap):
    if not valid(recipe):
        return
    if 'scope' in recipe:
        scopes={'all':'True','multiline':r"'\n' in d",'single line':r"'\n' not in d"}
        a,b=recipe['first'],recipe['second']
        for scope in dict.fromkeys([recipe['scope'],*scopes]):
            for first,second in ((a,b),(b,a)):
                rows=f"[(i,w,{TRANSFORMS[first]} if {scopes[scope]} else d) for i,w,d in rows]"
                expr=f"[(i,w,{TRANSFORMS[second]} if {scopes[scope]} else d) for i,w,d in {rows}]"
                yield 'text','extract',f'{scope} {first} then {second}',wrap(local,expr)
        return
    a,b=sorted([recipe['first'],recipe['second']])
    for marker in dict.fromkeys([recipe['marker'],'label','inline']):
        for op in (recipe['combine'],'or' if recipe['combine']=='and' else 'and'):
            name=f'{marker} {a} {op} {b}'
            yield 'boundary','headword',name,suppress(local,marker,[a,b],op)


def cross_page(local,separator,skipped):
    if not {'blocks','headword','extract'}<=local.functions.keys():
        return
    if skipped and 'accept_page' not in local.functions:
        return
    alias='_by_page'
    while alias in local.functions:
        alias+='_'
    tree=ast.parse(local.old)
    next(fn for fn in tree.body if isinstance(fn,ast.FunctionDef) and fn.name=='extract').name=alias
    condition='not accept_page(page)' if skipped else 'True'
    return ast.unparse(tree)+f'''

def extract(pages):
    rows = list({alias}(pages))
    for j, (i, word, text) in enumerate(rows):
        if i+1 >= len(pages) or (j+1 < len(rows) and rows[j+1][0] == i):
            continue
        page = pages[i+1]
        if {condition}:
            parts = []
            for block in blocks(page):
                if headword(block):
                    break
                if block.get_text(strip=True):
                    parts.append(block.get_text().strip())
            if parts:
                rows[j] = (i, word, {separator!r}.join([text]+parts))
    return rows
'''


def proposals(local,info,wrap):
    if info['defect'] not in ('text','continuation','boundary'):
        return
    diffs=[c['difference'] for c in local.evidence if isinstance(c['difference'],dict)]
    gaps=[d for d in diffs if d['paragraphs'][0]>d['paragraphs'][1]]
    if gaps and inside(info) and info['defect']!='boundary':
        for guard in ('internal','body_style','minority_style','previous_style','nested','linked','multiple','mixed'):
            yield 'boundary','headword','label '+guard,suppress(local,'label',[guard]),9
    if gaps and any(not p['failure'].get('closed') for p in info['pairs']):
        for sep in ('\n\n',' '):
            for skipped in (False,True):
                yield 'continuation','extract',f'page prefix {sep!r} skipped={skipped}',cross_page(local,sep,skipped),6
    if info['defect']!='text':
        return
    for label,expr in TRANSFORMS.items():
        yield 'text','extract',label,wrap(local,'[(i,w,'+expr+') for i,w,d in rows]'),1
