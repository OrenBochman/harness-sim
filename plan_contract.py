"""Trusted test templates. The planner chooses a contract, never executable Python."""
import ast
from collections import Counter

import parser_trial
import sim_trial
import sim_portfolio
import structural
import ast_repairs

LAYOUTS = {
    'term': ('<dl><dt>Elm</dt><dd>Tall tree</dd></dl>', 'dt', 'dd'),
    'heading': ('<h2>Elm</h2><p>Tall tree</p>', 'h2', 'p'),
    'container': ('<div><p>Elm</p><p>Tall tree</p></div>', 'div > p:first-child', 'p'),
    'inline': ('<p><b>Elm</b> Tall tree</p>', 'p > b', ''),
    'sibling': ('<p><span>Elm</span></p><p>Tall tree</p>', 'p > span', 'p'),
}
API = {
    'select': "assert page.select_one('p').get_text() == 'Elm'",
    'children': "assert page.contents[0].name == 'p'",
    'siblings': "assert page.p.find_next_sibling('p').text == 'Oak'",
    'index': "assert [i for i, p in enumerate([page])] == [0]",
}


def mock(layout):
    if layout=='rows':
        return 'def extract(pages): return [(0, "Elm", "Tall tree")]'
    _,selector,sibling=LAYOUTS[layout]
    return f"""def extract(pages):
    out=[]
    for i,page in enumerate(pages):
        for tag in page.select({selector!r}):
            word=' '.join(tag.get_text().split())
            block=tag.parent if tag.name=='span' else tag
            if {sibling!r}:
                following=block.find_next_sibling({sibling!r})
                text=' '.join(following.get_text().split()) if following else ''
            else:
                text=' '.join(tag.parent.get_text(' ').split()).removeprefix(word).strip()
            if word and text: out.append((i,word,text))
    return out"""


def block(case):
    lines = ["def test_contract(extract):",
             "    page = BeautifulSoup('<body><p>Elm</p><p>Oak</p></body>', 'html.parser').body",
             "    "+API[case['api']],
             "    pages = [BeautifulSoup(s,'html.parser').body for s in "+repr(case['pages'])+"]",
             "    rows = extract(pages)",
             "    assert isinstance(rows, list)",
             "    assert all(type(i) is int and 0 <= i < len(pages) and isinstance(w,str) and isinstance(d,str) for i,w,d in rows)"]
    if case['layout']!='rows' and not case.get('advisory'):
        lines.append("    assert [tuple(r) for r in rows] == "+repr(list(map(tuple,case['expected']))))
        # A constant parser can satisfy a one-row fixture. It must also handle an
        # independent, empty page without inventing the expected row.
        lines.append("    assert extract([BeautifulSoup('<body></body>', 'html.parser').body]) == []")
    return '\n'.join(lines)


def execute(case,code):
    # Rebuild assertions from bounded literal data every time. Model prose is never run.
    runner = code+'\n'+block(case)+'\n_subject = extract\ndef extract(pages):\n    test_contract(_subject)\n    return []'
    return parser_trial.execute(runner,[])==[]


def prepare(plan,cases,title,old):
    layout=plan.get('layout','rows')
    if layout not in LAYOUTS:
        layout='rows'
    api=plan.get('api','select')
    if api not in API:
        api='select'
    source=mock(layout)
    selected=[]
    rejected=0
    for raw in cases:
        case=dict(raw,layout=layout,api=api)
        if (layout=='rows' or not case.get('expected') or len(block(case))>850 or not execute(case,source)
                or execute(case,'def extract(pages): return []')):
            rejected+=1
            continue
        selected.append(case)
    if not selected:
        html=LAYOUTS[layout][0] if layout!='rows' else '<p>Elm</p>'
        standard=dict(title=title,layout=layout,api=api,pages=['<body>'+html+'</body>'],
                      expected=[[0,'Elm','Tall tree']] if layout!='rows' else [])
        if not execute(standard,source):
            raise ValueError('Built-in synthetic contract failed')
        selected.append(standard)
    for case in selected:
        case['before']=('pass' if execute(case,old) else 'fail') if old else 'unavailable'
    return selected,rejected


def features(code):
    result=Counter()
    for n in ast.walk(ast.parse(code)):
        result[type(n).__name__]+=1
        if isinstance(n,ast.Attribute):
            result['api.'+n.attr]+=4
        if isinstance(n,ast.Constant) and isinstance(n.value,str):
            result['str.'+n.value[:80]]+=2
    return result


def alternatives(code,structure,seen):
    """Condition the greedy DPP on the rejected draft. Test at most three alternatives."""
    anchor=dict(features=features(code),name='anchor')
    entries=[(anchor,10.)]
    pool=[('structure',s) for s in structural.alternatives(structure)]
    pool.extend(ast_repairs.variants(code,'fixture mismatch').items())
    known={sim_trial.fingerprint(code)}
    for name,source in pool:
        key=sim_trial.fingerprint(source)
        if key in known or seen(source):
            continue
        known.add(key)
        entries.append((dict(features=features(source),name=name,code=source),1.0))
    return [item for item,_ in sim_portfolio.diverse(entries,4) if item is not anchor]


def behavior(code):
    """Compare observable outputs on synthetic probes only, including page boundaries."""
    pages=[t[1] for t in ast_repairs.SPECS]
    pages.extend(['<body><div><p>Oak</p><p>Hard wood</p></div></body>',
                  '<body><p><b>Elm</b> Tall tree</p><p><b>Elm</b> Tall tree</p></body>'])
    rows=parser_trial.execute(code,pages,contract='list')
    if not isinstance(rows,list):
        return None
    return rows


def mismatch(code,cases):
    for case in cases:
        if case['after']!='fail':
            continue
        rows=parser_trial.execute(code,case['pages'],contract='list')
        if isinstance(rows,str):
            return 'Synthetic execution raised '+rows
        return 'Synthetic expected '+repr(case['expected'])[:220]+' but returned '+repr(rows)[:220]
    return 'Check the verified synthetic contract'


def certify(cases,pages,expected,has_parent):
    """Only gate layout examples with observed label paths and a passing control."""
    for case in cases:
        layout=case['layout']
        if layout=='rows':
            case['gate']='types'
            continue
        hits=structural.probe(pages,expected,LAYOUTS[layout][1]).get('matching_keys',0)
        case['witnesses']=hits
        if hits and (not has_parent or case['before']=='pass'):
            case['gate']='witnessed'
        else:
            # Keep the API/type checks in preflight even for irrelevant layouts.
            case['advisory']=True
            case['gate']='advisory'
