"""Local reference alignment. Return anonymous shapes, counts and generic code only."""
from collections import Counter,defaultdict
import re

TAGS = set('body p div span section article b strong em i a br dl dt dd ol ul li h1 h2 h3 h4 h5 h6 table tr td th sup sub blockquote'.split())


def plain(text):
    return ' '.join(text.split())


def shape(node,depth=0):
    name = node.name if node.name in TAGS else 'other'
    if depth>=3:
        return name
    children = node.find_all(recursive=False,limit=5)
    return name+('('+','.join(shape(c,depth+1) for c in children)+')' if children else '')


def probe(pages,expected,selector):
    # CSS structural queries only. No attributes, text predicates or unbounded nesting.
    if not isinstance(selector,str) or len(selector)>90:
        return {'error':'short CSS selector required'}
    atom = r'(?:'+'|'.join(sorted(TAGS))+r')(?::(?:first-child|last-child|nth-child\([1-9]\d?\)))?'
    if not re.fullmatch(atom+r'(?:(?:\s*[>+~]\s*|\s+)'+atom+r'){0,3}',selector.strip()):
        return {'error':'use tag names, child, descendant, sibling or nth-child CSS'}
    targets = defaultdict(set)
    for i,w,_ in expected:
        targets[i].add(plain(w))
    hits = set()
    shapes = Counter()
    count = covered = 0
    for i,page in enumerate(pages):
        nodes = page.select(selector)
        if nodes:
            covered += 1
        count += len(nodes)
        for node in nodes:
            for child in (node,node.find(True)):
                if child:
                    word = plain(child.get_text())
                    if word in targets[i]:
                        hits.add((i,word))
        for node in nodes[:4]:
            shapes[shape(node)[:180]] += 1
    return dict(matches=count,pages=covered,matching_keys=len(hits),trees=shapes.most_common(3))


def structure(pages,expected):
    """Find recurring label paths using page-aligned keys. No text in results."""
    keys = {(i,plain(w)) for i,w,_ in expected}
    paths = defaultdict(set)
    counts = Counter()
    shapes = Counter()
    for i,page in enumerate(pages):
        for node in page.find_all(list(TAGS)):
            if node.name in ('div','li','article','section','p','dt'):
                shapes[shape(node)[:130]] += 1
            if node.name in ('section','article','body'):
                continue
            name = node.name
            parent = node.parent.name
            path = parent+' > '+name if parent in TAGS else name
            counts[path] += 1
            word = plain(node.get_text())
            if (i,word) in keys:
                paths[path].add((i,word))
    return dict(expected=len(expected),unique_keys=len(keys),
                aligned=[dict(css=k,hits=len(v),nodes=counts[k]) for k,v in
                         sorted(paths.items(),key=lambda pair:-len(pair[1]))[:6]],
                trees=shapes.most_common(7))


def template(report):
    """Try a repeated container with a label paragraph and continuation paragraphs."""
    candidates = [(count,name.split('(')[0]) for name,count in report['trees']
                  if name.startswith(('div(p','li(p','article(p','section(p'))]
    if not candidates:
        return ''
    tag = min(candidates,key=lambda pair:abs(pair[0]-report['expected']))[1]
    return f"""def extract(pages):
    rows = []
    for i, page in enumerate(pages):
        for box in page.select('{tag}'):
            paragraphs = box.find_all('p', recursive=False)
            if len(paragraphs) < 2:
                continue
            word, *rest = [' '.join(p.get_text().split()) for p in paragraphs]
            text = '\\n\\n'.join(p for p in rest if p)
            if word and text:
                rows.append((i, word, text))
    return rows"""


def alternatives(report):
    """Try common label/definition layouts without embedding any reference values."""
    container = template(report)
    if container:
        yield container
    for alignment in report['aligned'][:3]:
        selector = alignment['css']
        parent,_,tag = selector.partition(' > ')
        if tag in ('span','strong','b','i','em','a'):
            body = """block = label.find_parent(['p','li','dt','div'])
            if not block:
                continue
            text = ' '.join(block.get_text().split())
            if not text.startswith(word):
                continue
            text = text[len(word):].lstrip(' :–—')
            if not text:
                sibling = block.find_next_sibling(['p','dd'])
                text = ' '.join(sibling.get_text().split()) if sibling else ''"""
        elif tag in ('p','dt','h2','h3','h4'):
            body = """sibling = label.find_next_sibling()
            if not sibling or sibling.name not in ('dd','p','div'):
                continue
            text = ' '.join(sibling.get_text().split())"""
        else:
            continue
        yield f"""def extract(pages):
    out = []
    for i,page in enumerate(pages):
        for label in page.select({selector!r}):
            word = ' '.join(label.get_text().split())
            {body}
            if word and text:
                out.append((i,word,text))
    return out"""


def landmarks(pages,expected):
    """Describe source neighborhoods without returning text, attributes or custom tags."""
    result = {}
    for side,j in [('first',0),('middle',len(expected)//2),('last',-1)]:
        page,word,_ = expected[j]
        nodes = pages[page].find_all(list(TAGS))
        matches = [x for x in nodes if plain(x.get_text())==plain(word)]
        hit = matches[-1 if side=='last' else 0] if matches else None
        path = []
        while hit and len(path)<4:
            path.append(hit.name if hit.name in TAGS else 'other')
            if hit.name=='body':
                break
            hit = hit.parent
        result[side] = dict(page=page,label_path=' > '.join(reversed(path)) or 'unaligned',
                            matching_nodes=len(matches))
    return result
