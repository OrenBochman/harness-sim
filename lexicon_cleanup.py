"""Selective repair for English linked indexes with damaged double Ls."""
from functools import lru_cache
from pathlib import Path
import re

# Small portable core. Optional local word lists cover additional inflections.
CORE = frozenset("""
all well will williams still full call called calling calls follow follows following
followed allow allowed allows allowing small smaller fall fell tell
usually generally especially really actually finally commonly equally
normally literally essentially originally occasionally naturally logically
typically specifically necessarily intellectually intellectual
intellect intelligence intelligent collection collective collected
illustrate illustration especially universally fundamentally practically
""".split())


@lru_cache(maxsize=1)
def vocabulary():
    words = set(CORE)
    for lang in ('american-english', 'british-english'):
        path = Path('/usr/share/dict') / lang
        if path.is_file():
            words.update(path.read_text(encoding='utf8').lower().splitlines())
    return words


def damaged(lines):
    # Require independent recurring evidence before changing any definition.
    body = '\n'.join(lines)
    return (len(re.findall(r'\b[a-z]{2,}l y\b', body, re.I)) >= 10
            and len(re.findall(r'\b(?:intel ect\w*|wel  |wil  |al  )', body, re.I)) >= 5)


def repair(line, words):
    # A missing l consumes one space. Keep the other at word boundaries.
    def ending(m):
        left = m[1]
        candidate = left.lower() + 'l'
        if candidate in words and (left.lower() not in words or candidate in CORE):
            return left + ('L' if left.isupper() else 'l')
        return m[0]

    line = re.sub(r"\b([A-Za-z]+[lL]) (?= |[.,;:!?\-’'”)])", ending, line)

    def internal(m):
        left, right = m.groups()
        result = left + 'l' + right
        if result.lower() in words and (right == 'y' or result.lower() in CORE
                                        or left.lower() not in words or right not in words):
            return left + 'l'
        return m[0]

    line = re.sub(r'\b([A-Za-z]+l) (?=([a-z]+)\b)', internal, line)
    return ' '.join(line.split())


def clean_definition(nodes):
    parts = []
    previous = ''
    for node in nodes:
        value = repair(node.get_text(), vocabulary())
        if not value:
            previous = ''
            continue
        # Retain short headings, complete sentences and explicit blank lines.
        if (len(previous) >= 50 and value[0].islower()
                and previous[-1] not in '.!?:;”’' and not node.find(['b', 'strong'])):
            if value.startswith('known'):
                parts[-1] = re.sub(r'\b([Ww]el)$', r'\1l', parts[-1])
            parts[-1] += ('' if previous.endswith('-') else ' ') + value
        else:
            parts.append(value)
        previous = value
    return '\n\n'.join(parts)
