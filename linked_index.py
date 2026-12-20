"""Adapter for a paragraph index pointing to definitions across spine files."""
from collections import defaultdict
import posixpath
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from markdownify import markdownify

from lexicon_cleanup import clean_definition, damaged


def plain(node):
    return ' '.join(node.get_text().split())


def target(name, href, resolve):
    link = urlsplit(href)
    if link.scheme or link.netloc or not link.fragment:
        return None
    chapter = resolve(posixpath.dirname(name), link.path) if link.path else name
    return chapter, unquote(link.fragment)


def index_run(links, values):
    """Find consecutive, single-link paragraphs with nondecreasing targets."""
    best, run = [], []
    for i, items in enumerate(links):
        if len(items) != 1 or not values[i]:
            run = []
            continue
        position, label, anchor = items[0]
        if position <= i or label != values[i]:
            run = []
            continue
        if run and (position < run[-1][1] or i >= run[0][1]):
            run = []
        run.append((i, position, label, anchor))
        if len(run) > len(best):
            best = run
    if len(best) < 3:
        raise ValueError('No linked index')
    return best


def indexed_rows(chapters, source, filename, resolve):
    paragraphs, anchors, extra = [], {}, {}
    for name, body in chapters:
        nodes = body.find_all('p')
        for p in nodes:
            for node in [p, *p.select('[id]')]:
                if node.get('id'):
                    anchors[name, node['id']] = len(paragraphs)
            paragraphs.append((name, p))
        extra[name] = body
    values = [plain(p) for _, p in paragraphs]
    links = []
    for name, p in paragraphs:
        items = []
        for a in p.select('a[href]'):
            dest = target(name, a['href'], resolve)
            items.append((anchors.get(dest, -1), plain(a), dest))
        links.append(items)
    index = index_run(links, values)
    start, last = index[0][1], index[-1][1]
    # A separate front-matter navigation block points to the appendix.
    stops = [j for group in links[index[-1][0] + 1:start]
             for j, _, _ in group if j > last]
    if not stops:
        raise ValueError('Missing end-of-lexicon navigation target')
    stop = min(stops)
    repair_text = damaged(node.get_text() for _, node in paragraphs[start:stop])
    grouped = defaultdict(list)
    for _, pos, label, anchor in index:
        grouped[pos].append((label, anchor))

    rows = []
    boundaries = [*grouped, stop]
    for pos, end in zip(boundaries, boundaries[1:]):
        first = pos
        while first < end and not values[first]:
            first += 1
        if first < end and re.fullmatch('[A-Z]', values[first]):
            first += 1
        if first >= end or paragraphs[first][1].find(['b', 'strong']) is None:
            raise ValueError('Index does not resolve to a bold heading')
        # A long heading may wrap across successive fully bold paragraphs.
        body_start = first + 1
        while body_start < end:
            node = paragraphs[body_start][1]
            bold = node.find_all(['b', 'strong'])
            if not bold or ''.join(plain(b) for b in bold).replace(' ', '') != values[body_start].replace(' ', ''):
                break
            body_start += 1
        definition = '\n\n'.join(v for v in values[body_start:end] if v)
        if not definition:
            raise ValueError('Empty definition')
        original = definition
        if repair_text:
            definition = clean_definition(node for _, node in paragraphs[body_start:end])
        for word, (name, anchor) in grouped[pos]:
            number = len(rows) + 1
            rows.append(dict(source_id=source, source=filename, ordinal=number,
                             page_id=f'{source}/{number}', member=name, anchor=anchor,
                             headword=word, lookup_key=' '.join(unicodedata.normalize('NFKC', word).casefold().split()),
                             definition=definition, shared_target=len(grouped[pos]) > 1,
                             heading_lines=body_start-first))
            if repair_text:
                rows[-1]['definition_original'] = original
    # Keep complete outer documents and slice the boundary chapters at paragraphs.
    docs = {'front': [], 'back': [], 'between': []}
    order = {name: i for i, name in enumerate(extra)}
    for name, body in extra.items():
        for a in body.select('a'):
            a.unwrap()
        for part, index_pos in [('front', start), ('back', stop)]:
            boundary_name, boundary_p = paragraphs[index_pos]
            if name == boundary_name:
                nodes = body.find_all('p')
                n = next(i for i, p in enumerate(nodes) if p is boundary_p)
                html = ''.join(str(p) for p in (nodes[:n] if part == 'front' else nodes[n:]))
            elif (order[name] < order[boundary_name]) == (part == 'front'):
                html = str(body)
            else:
                continue
            md = markdownify(html, heading_style='ATX').strip()
            if md:
                docs[part].append(md)
    return rows, docs
