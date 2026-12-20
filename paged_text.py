"""Alphabetical plain-text entries in EPUBs converted from paginated books."""
from bisect import bisect_right
import re

from auto_lexicon import UnsupportedLayout, plain


def split_entry(node):
    if node.name != 'p':
        return None
    # Literal space runs carry information lost by whitespace normalization.
    parts = re.split(' {2,}', node.get_text().strip(), maxsplit=1)
    if len(parts) != 2:
        return None
    word, meaning = parts
    if (not re.match('[A-Za-z]', word) or len(word) > 64 or len(word.split()) > 7
            or word.endswith(tuple('.,;:!?')) or (word.isupper() and len(word) > 1)):
        return None
    return word, ' '.join(meaning.split())


def alphabetic_run(candidates):
    """Longest nondecreasing run of initials, retaining ties within letters."""
    tails, ends, previous = [], [], {}
    for i, (word, _) in candidates.items():
        letter = word[0].lower()
        rank = bisect_right(tails, letter)
        previous[i] = ends[rank - 1] if rank else None
        tails[rank:rank+1] = [letter]
        ends[rank:rank+1] = [i]
    result = []
    i = ends[-1] if ends else None
    while i is not None:
        result.append(i)
        i = previous[i]
    return result[::-1]


def detect_paged(pages):
    stream = [(c, node) for c, (_, body) in enumerate(pages)
              for node in body.find_all(['p', 'div'])
              if node.name == 'p' or not node.contents]
    markers = [i for i, (_, node) in enumerate(stream) if node.name == 'div']
    if len(markers) < 5:
        raise UnsupportedLayout('Missing page separators')
    candidates = {i: pair for i, (_, n) in enumerate(stream) if (pair := split_entry(n))}
    run = alphabetic_run(candidates)
    if (len(run) < 24 or len(run) < .8 * len(candidates)
            or len({candidates[i][0][0].lower() for i in run}) < 4):
        raise UnsupportedLayout('No clear alphabetic run')
    selected = set(run)
    # Validate the spacing rule against repeated page headers. A marker
    # without a matching header is insufficient evidence by itself.
    repeated = 0
    skip = set()
    for left, right in zip(markers, markers[1:] + [len(stream)]):
        header = left + 1
        while header < right and not plain(stream[header][1]):
            header += 1
        if header >= right or header in selected:
            continue
        label = plain(stream[header][1])
        if label.isdecimal():
            skip.add(header)
            header += 1
            if header >= right or header in selected:
                continue
            label = plain(stream[header][1])
        if any(i in selected and candidates[i][0].casefold() == label.casefold()
               for i in range(header + 1, right)):
            repeated += 1
            skip.add(header)
        if header + 1 < right and plain(stream[header + 1][1]).isdecimal():
            skip.add(header + 1)
    if repeated < max(3, len(markers) * .4):
        raise UnsupportedLayout('Not enough matching headers')
    end = next((i for i in markers if i > run[-1]), len(stream))
    return stream, candidates, selected, skip, run[0], end


def extract_paged(plan):
    stream, candidates, selected, skip, start, stop = plan
    records = []
    docs = dict(front=[], back=[], between=[], review=[])
    for i, (chapter, node) in enumerate(stream):
        value = plain(node)
        if not value:
            continue
        if i < start or i >= stop:
            docs['front' if i < start else 'back'].append(value)
        elif i in selected:
            word, definition = candidates[i]
            records.append((chapter, node, word, [definition]))
        elif i not in skip:
            if i in candidates:
                docs['review'].append(f'Chapter {chapter + 1} · ambiguous boundary\n\n{value}')
            records[-1][3].append(value)
    return [(c, node, word, '\n\n'.join(parts)) for c, node, word, parts in records], docs
