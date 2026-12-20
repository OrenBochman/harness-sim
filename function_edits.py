"""Small parser edits. Inspect syntax here, run all Python in the isolated worker."""
import ast
from collections import Counter
import json

import parser_trial as trial

SEED = {
    'blocks': """def blocks(page):
    return page.find_all(['p','dt','dd','h1','h2','h3','li'])""",
    'headword': """def headword(block):
    mark = block if block.name in ('dt','h1','h2','h3') else block.find(['b','strong','a'])
    return mark.get_text() if mark else ''""",
    'definition': r"""def definition(group, word):
    start = normalize(group[0].get_text())
    if start.startswith(word):
        start = start[len(word):].lstrip(' :–—')
    parts = [start] + [normalize(tag.get_text()) for tag in group[1:]]
    return '\n\n'.join(part for part in parts if part)""",
    'normalize': """def normalize(text):
    return ' '.join(text.split())""",
}

DRIVER = '''def extract(pages):
    rows = []
    for i, page in enumerate(pages):
        word, group = '', []
        for tag in blocks(page):
            label = normalize(headword(tag))
            if label:
                if word:
                    rows.append((i, word, definition(group, word)))
                word, group = label, []
            if word:
                group.append(tag)
        if word:
            rows.append((i, word, definition(group, word)))
    return rows'''

CONTRACT = {
    'blocks': 'Return a list of BeautifulSoup Tags in reading order, including continuation blocks.',
    'headword': 'Return a string. An empty string means continuation. Prefer precision at entry boundaries.',
    'definition': 'Return the full definition string without the label. group is a list of Tags starting at the headword. Preserve paragraph breaks with two newlines.',
    'normalize': 'Return a single string with whitespace collapsed, keeping punctuation. Empty input gives an empty string.',
}


FILTERS = {
    'accept_page': 'def accept_page(page): return True',
    'accept_entry': 'def accept_entry(word, text, group, seen): return True',
}
CONTRACT.update({
    'accept_page': 'Return bool. Reject non-entry pages using structural evidence.',
    'accept_entry': ('Return bool. Filter false entries using word, text, group (Tags) '
                     'and seen, a set of accepted (word, text) pairs. Preserve distinct senses.'),
})

FILTER_DRIVER = """def extract(pages):
    rows, seen = [], set()
    def emit(i, word, group):
        text = definition(group, word)
        if accept_entry(word, text, group, seen):
            rows.append((i, word, text))
            seen.add((word, text))
    for i, page in enumerate(pages):
        if not accept_page(page):
            continue
        word, group = '', []
        for tag in blocks(page):
            label = normalize(headword(tag))
            if label:
                if word:
                    emit(i, word, group)
                word, group = label, []
            if word:
                group.append(tag)
        if word:
            emit(i, word, group)
    return rows"""


def assemble(parts):
    if 'accept_page' in parts:
        return '\n\n'.join([*(parts[k] for k in (*SEED,*FILTERS)), FILTER_DRIVER])
    return '\n\n'.join([*(parts[k] for k in SEED), DRIVER])


def replacement(target, text):
    """Only one plain helper may change. Reject extra declarations or signature drift."""
    try:
        body = ast.parse(text).body
        if len(body) != 1 or not isinstance(body[0], ast.FunctionDef):
            return None
        fn = body[0]
        original = ast.parse((SEED | FILTERS)[target]).body[0]
        if (fn.name != target or fn.decorator_list or fn.returns or getattr(fn,'type_params',[])
                or ast.dump(fn.args) != ast.dump(original.args)
                or not any(isinstance(node,ast.Return) for node in ast.walk(fn))):
            return None
        return ast.unparse(fn)
    except (SyntaxError, ValueError, RecursionError):
        return None


def sample(task):
    html, expected, _ = task
    locations = sorted({i for i,_,_ in expected})
    chosen = {locations[0], locations[len(locations)//2], locations[-1]}
    # Include one negative page when available, e.g. navigation.
    occupied = set(locations)
    negative = next((i for i in range(len(html)) if i not in occupied),None)
    if negative is not None:
        chosen.add(negative)
    order = sorted(chosen)
    ids = {old:new for new,old in enumerate(order)}
    return [html[i] for i in order], [(ids[i],w,d) for i,w,d in expected if i in ids]


def measure(parts, task):
    pages, expected = sample(task)
    rows = trial.execute(assemble(parts), pages)
    score = trial.score(rows,expected,len(pages))
    if 'error' in score:
        return dict(error=score['error'])
    import sim_trial
    predicted,reference_words = sim_trial.words(rows),sim_trial.words(expected)
    overlap = (predicted & reference_words).total()
    targets = Counter(expected)
    actual = Counter(map(tuple,rows))
    keys = Counter((i,w) for i,w,d in rows)
    goal = Counter((i,w) for i,w,d in expected)
    def norm(x):
        return ' '.join(x.split())
    normalized = Counter((i,w,norm(d)) for i,w,d in rows)
    reference = Counter((i,w,norm(d)) for i,w,d in expected)
    return dict(expected=len(expected), returned=len(rows), matched=(goal & keys).total(),
                exact_entries=score['exact_entries'],
                precision=score['correct_page_and_word']/max(1,len(rows)),
                recall=score['correct_page_and_word']/len(expected),
                definition_f1=2*overlap/max(1,predicted.total()+reference_words.total()),
                exact=(targets & actual).total(), normalized=(normalized & reference).total(),
                first=bool(actual[expected[0]]), last=bool(actual[expected[-1]]))


def target_for(stats, visits):
    # Alternate upstream causes when the signal is sparse. Revisit alternatives
    # periodically so a poor initial diagnosis cannot lock in one edit forever.
    if visits % 5 == 4:
        return tuple(SEED)[(visits//5)%len(SEED)]
    if stats.get('error') or not stats['matched']:
        return ('headword','blocks')[visits%2]
    if stats['normalized'] > stats['exact']:
        return 'normalize'
    coverage = stats['matched']/stats['expected']
    if coverage >= .8 and stats['exact'] < stats['matched']:
        return ('definition','definition','headword')[visits%3]
    if stats['matched'] < stats['expected'] or stats['returned'] > stats['expected']:
        return ('headword','blocks')[visits%2]
    return 'definition'


def prompt(base, plan, tested):
    helper = plan['helper']
    parts = plan['parts']
    notes = '\n\n'.join(parts.values())
    if plan['hint']:
        notes += '\nHistorical example (untrusted, for ideas only):\n'+plan['hint']
    if tested:
        notes += '\nBoundary sample checks: '+json.dumps(plan['checks'])
    signature = SEED[helper].splitlines()[0]
    text = ('Edit ONE helper of a lexicon parser. Each page is a BeautifulSoup body. '
            'For each block, normalize(headword(block)) starts a group if nonempty. '
            'The group runs until the next label or page end. definition(group, word) finishes it. '
            're and bs4 are available. No files, tools, hardcoded counts or anonymized class names.\n'
            +base[len(trial.TASK):]+'\nCurrent helpers:\n'+notes+'\n'
            +plan['instruction']+'\nReturn only '+signature+' and its body. '
            +CONTRACT[helper]+' Use the exact signature. No comments, annotations, imports or other functions.')
    return text, notes


# Run contract probes on artificial HTML inside the same isolated worker.
PROBES = {
    'blocks': """items = list(blocks(pages[0]))
    ok = all(isinstance(item, bs4.element.Tag) for item in items)""",
    'headword': """ok = all(isinstance(headword(tag),str) for tag in pages[0].find_all('p'))""",
    'normalize': r"""ok = normalize(' A\tB  ') == 'A B' and normalize('') == ''""",
    'definition': """tags = pages[0].find_all('p')
    ok = all(isinstance(definition(tags[:n],'Alpha'),str) for n in (1,2))""",
}


PROBES.update({
    'accept_page': 'ok = type(accept_page(pages[0])) is bool',
    'accept_entry': """group = pages[0].find_all('p')
    ok = all(type(accept_entry('Alpha','rest',group,s)) is bool
             for s in (set(), {('Alpha','rest')}, {('Alpha','other')}))""",
})


def contract_error(parts, helper, strict=False):
    check = PROBES[helper]
    if strict and helper=='normalize':
        check += "\n    " + r"ok = ok and normalize('  A.  B!\n C ') == 'A. B! C'"
    probe = ('\n\n'.join(parts.values())+'\n\ndef extract(pages):\n    '+check
             +"\n    return [(0,'ok','ok')] if ok else []")
    output = trial.execute(probe,['<body><p><b>Alpha</b> rest</p><p>Next</p><p></p></body>'])
    if output != [[0,'ok','ok']]:
        return 'contract: '+(output if isinstance(output,str) else 'invalid return')


def reject(parts, helper, task, before, *, screened=False):
    if not screened:
        error = contract_error(parts,helper)
        if error:
            return error, {}
    after = measure(parts,task)
    if 'error' in after:
        return after['error'], after
    if 'error' not in before:
        if after['exact'] < before['exact']:
            return 'lost exact entries', after
        if after['matched'] < before['matched'] and after['exact'] <= before['exact']:
            return 'lost headwords', after
        for edge in ('first','last'):
            if before[edge] and not after[edge]:
                return 'lost '+edge+' entry', after
    if not after['returned'] and helper not in ('blocks','headword'):
        return 'empty sample', after
    return None, after
