"""Conservative structural detection for unprofiled, alphabetized EPUBs."""
from collections import Counter, defaultdict
from statistics import median

from markdownify import markdownify


class UnsupportedLayout(ValueError):
    pass


def plain(tag):
    return ' '.join(tag.get_text().split())


def style(tag):
    return tag.name, tuple(tag.get('class', ()))


def ordered(words):
    keys = [w.casefold() for w in words if w]
    return (len(keys) >= 12 and len(set(keys)) >= .55 * len(keys)
            and sum(x <= y for x, y in zip(keys, keys[1:])) >= .75 * (len(keys) - 1))


def toc_chapters(pages):
    for start, (_, body) in enumerate(pages):
        labels = [plain(a) for a in body.select("p a[href]") if plain(a)]
        if len(labels) < 12 or start + len(labels) >= len(pages):
            continue
        result = []
        for offset, label in enumerate(labels, 1):
            chapter_index = start + offset
            chapter_body = pages[chapter_index][1]
            nonempty = [p for p in chapter_body.find_all("p") if plain(p)]
            if len(nonempty) < 2:
                break
            link = nonempty[0].select_one("a[href]")
            if link is None or plain(link) != label or plain(nonempty[0]) != label:
                break
            definition = "\n\n".join(plain(p) for p in nonempty[1:])
            result.append((chapter_index, nonempty[0], label, definition))
        if len(result) == len(labels):
            return result
    return []


def detect(pages):
    """Collect repeated structures. Never depend on filenames or class literals."""
    pairs, blocks, spans, headings = (defaultdict(list) for _ in range(4))
    linked = 0
    for chapter, (_, body) in enumerate(pages):
        for node in body.find_all(['div', 'p', 'h2']):
            if node.name == 'div':
                if not node.get('class'):
                    continue
                nxt = node.find_next_sibling()
                if nxt and nxt.name == 'div' and style(node) != style(nxt):
                    pairs[style(node), style(nxt)].append((chapter, node, nxt))
                prev = node.find_previous_sibling(['p', 'div'])
                if prev and prev.name == 'p':
                    blocks[style(node)].append((chapter, prev, node))
            elif node.name == 'h2':
                headings[style(node)].append((chapter, node, None))
            else:
                if node.find('a', href=True):
                    linked += 1
                for head in node.find_all(['span', 'strong']):
                    if head.name == 'span' and not head.get('class'):
                        continue
                    word = plain(head)
                    if word and plain(node).startswith(word):
                        spans[style(head)].append((chapter, node, head))
                        break
    # A fully matched TOC outranks styling on the TOC labels themselves.
    if linked >= 12 and len(pages) >= 13:
        chapters = toc_chapters(pages)
        if chapters:
            return 'toc-chapters', chapters
    for candidates in sorted(pairs.values(), key=len, reverse=True):
        if len(candidates) >= 12 and len({c for c, _, _ in candidates}) > len(pages) / 2:
            if ordered([plain(h) for _, h, _ in candidates]):
                return 'sibling-divs', candidates
    for candidates in sorted(blocks.values(), key=len, reverse=True):
        if len(candidates) >= 12:
            titles = [plain(h) for _, h, _ in candidates]
            if sum(bool(plain(b)) for _, _, b in candidates) > .95 * len(titles) and len(candidates) > 5 * len(pages) and sum(t.endswith(':') for t in titles) > .8 * len(titles) and ordered(titles):
                return 'paired-blocks', candidates
    for candidates in sorted(headings.values(), key=len, reverse=True):
        if len(candidates) >= max(12, 3 * len(pages)) and median(len(plain(h)) for _, h, _ in candidates) < 45:
            if ordered([plain(h) for _, h, _ in candidates]):
                return 'headings', candidates
    for candidates in sorted(spans.values(), key=len, reverse=True):
        if len(candidates) < 12:
            continue
        # Keep sparse letters inside the alphabet, exclude isolated examples
        # in the introduction and appendices.
        counts = Counter(c for c, _, _ in candidates)
        dense = [c for c in counts if counts[c] >= 3]
        if not dense:
            continue
        lo, hi = min(dense), max(dense)
        while lo - 1 in counts and counts[lo - 1] >= 2:
            lo -= 1
        while hi + 1 in counts and (counts[hi + 1] >= 2 or candidates[0][2].name == 'span'):
            hi += 1
        selected = [(c, p, h) for c, p, h in candidates if lo <= c <= hi]
        if candidates[0][2].name == 'strong':
            # Repeated bold labels in examples and tables are not headwords.
            styles = defaultdict(list)
            for _, node, head in selected:
                styles[style(node)].append(plain(head))
            valid = {k for k, values in styles.items() if len(set(values)) > .7 * len(values)}
            selected = [row for row in selected if style(row[1]) in valid]
        if ordered([plain(h) for _, _, h in selected]):
            return 'inline', selected
    if linked >= 3:
        return 'linked-index', []
    from paged_text import detect_paged
    return 'paged-text', detect_paged(pages)


def extract(pages, mode, candidates):
    """Return (chapter, node, headword, definition) plus surrounding Markdown."""
    if mode == 'paged-text':
        from paged_text import extract_paged
        return extract_paged(candidates)
    docs = dict(front=[], back=[], between=[])
    if mode == 'toc-chapters':
        first, last = candidates[0][0], candidates[-1][0]
        for c, (_, body) in enumerate(pages):
            if first <= c <= last:
                continue
            for a in body.find_all('a'):
                a.unwrap()
            md = markdownify(str(body), heading_style='ATX').strip()
            if md:
                docs['front' if c < first else 'back'].append(md)
        return candidates, docs
    by_page = defaultdict(list)
    for c, h, other in candidates:
        by_page[c].append((h, other))
    records = []
    for c, (_, body) in enumerate(pages):
        for a in body.find_all('a'):
            a.unwrap()
        if c not in by_page:
            part = 'front' if c < min(by_page) else 'back' if c > max(by_page) else 'between'
            md = markdownify(str(body), heading_style='ATX').strip()
            if md:
                docs[part].append(md)
            continue
        if mode in ('paired-blocks', 'sibling-divs'):
            for h, block in by_page[c]:
                word = plain(h).rstrip(':').strip()
                definition = ' '.join(block.get_text(' ', strip=True).split())
                records.append((c, h, word, definition))
            continue
        starts = {id(h): head for h, head in by_page[c]}
        current = None
        for node in body.find_all(['p', 'h1', 'h2', 'h3', 'tr', 'li']):
            if node.find_parent(['p', 'tr', 'li']):
                continue
            if id(node) in starts:
                head = starts[id(node)]
                word = plain(head if head is not None else node)
                tail = plain(node)[len(word):].lstrip(' :–—') if head is not None else ''
                current = [c, node, word, [tail] if tail else []]
                records.append(current)
            elif node.name in ('h1', 'h2', 'h3') or current is None:
                if plain(node):
                    docs['between'].append(markdownify(str(node), heading_style='ATX').strip())
            elif plain(node):
                current[3].append(node.get_text(' ', strip=True) if node.name == 'tr' else plain(node))
    for rec in records:
        if isinstance(rec[3], list):
            rec[3] = '\n\n'.join(rec[3])
    return records, docs
