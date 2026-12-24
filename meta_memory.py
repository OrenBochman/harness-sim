"""Small local SIM index. Only generated programs and anonymous structure enter it."""
import ast
from collections import Counter
import json
import math
import re

from sim_trial import fingerprint


def terms(text):
    return Counter(re.findall(r'[a-z][a-z_]+|h[1-6]', re.sub(r'\.c\d+', '', text.lower())))


def bm25(query, documents, tokenizer=terms):
    freq = Counter(word for doc in documents for word in doc)
    n = len(documents)
    mean = sum(d.total() for d in documents) / max(1, n) or 1
    return [sum(math.log1p((n-freq[w]+.5)/(freq[w]+.5)) * doc[w]*2.2 /
                (doc[w]+1.2*(.25+.75*doc.total()/mean)) for w in tokenizer(query) if w in doc)
            for doc in documents]


def read(path):
    if not path.is_file() or path.is_symlink():
        return ''
    return path.read_text(errors='replace')


def records(path):
    if path.is_symlink() or not path.is_file():
        return
    with path.open() as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


class Memory:
    def __init__(self, portfolio=False):
        self.groups = {}
        self.portfolio = portfolio
        self.sequence = 0
        self.evidence = {}
        self.lane = None

    def observe(self, row):
        if self.portfolio and row.get('parent_key') and row['pair_end']:
            key = row['layout'],row['parent_key']
            wins, tries = self.evidence.get(key, (0,0))
            self.evidence[key] = wins + int(row['parent_score'] > 0), tries + 1

    def add(self, folder, row, layout, diagnostics):
        if row.get('error') or not row.get('returned') or not row.get('reward'):
            return
        index = row.get('id', row.get('attempt'))
        if not isinstance(index, int):
            return
        group = self.groups.setdefault(layout, {})
        if len(group) >= 16 and row['reward'] <= min(r['reward'] for r in group.values()):
            return
        code = read(folder/f'{index}.code.txt') or read(folder/f'attempt-{index}.txt')
        if not code:
            return
        try:
            compact = ast.unparse(ast.parse(code))
        except (RecursionError, ValueError, SyntaxError):
            return
        key = fingerprint(code)
        if key in group and group[key]['reward'] >= row['reward']:
            return
        group[key] = dict(code=code, compact=compact, reward=row['reward'], layout=layout,
                          origin=f'{folder.name}/{index}', key=key, passed=row.get('passed', False),
                          tokens=terms(diagnostics+' '+compact+' '+row.get('idea','')))
        if self.portfolio:
            from sim_portfolio import tokens
            self.sequence += 1
            structure = diagnostics.partition('Common elements:')[2] or diagnostics
            group[key].update(sequence=self.sequence, features=tokens(structure+' '+compact))
        if len(group) > 16:
            del group[min(group, key=lambda k:group[k]['reward'])]

    def import_runs(self, root, current):
        folders = [folder for folder in sorted(root.iterdir())
                   if folder != current and not folder.is_symlink() and folder.is_dir()
                   and (read(folder/'complete') or read(folder/'stopped'))]
        manifest = []
        for folder in folders:
            path = folder/'scores.jsonl'
            try:
                stat = path.stat()
                manifest.append([folder.name, stat.st_mtime_ns, stat.st_size])
            except OSError:
                manifest.append([folder.name, None, None])
        cache_path = current/'memory-index.json'
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text())
                if cached.get('schema') == 1 and cached.get('manifest') == manifest:
                    self.groups = cached.get('groups', {})
                    for group in self.groups.values():
                        for item in group.values():
                            item['tokens'] = Counter(item.get('tokens', {}))
                    self.sequence = cached.get('sequence', 0)
                    self.evidence = {tuple(item['key']): tuple(item['value'])
                                     for item in cached.get('evidence', [])}
                    return
            except (OSError, TypeError, ValueError, KeyError):
                pass
        for folder in folders:
            base = read(folder/'initial.txt')
            for r in records(folder/'scores.jsonl'):
                self.observe(r)
                if r.get('layout'):
                    base = read(folder/f"book-{int(r['book'])}.txt")
                if base:
                    self.add(folder, r, signature(base), base)
        payload = dict(schema=1, manifest=manifest, portfolio=self.portfolio,
                       sequence=self.sequence, groups=self.groups,
                       evidence=[dict(key=list(key), value=list(value))
                                 for key, value in self.evidence.items()])
        try:
            cache_path.write_text(json.dumps(payload))
        except (OSError, TypeError, ValueError):
            pass

    def select(self, method, layout, query, rng):
        self.lane = None
        pool = [r for g in self.groups.values() for r in g.values()
                if len(r['compact']) <= 1900]
        if not pool or method == 'none':
            return None
        if method == 'portfolio' and self.portfolio:
            from sim_portfolio import select
            parent,self.lane = select(pool,layout,query,rng,self.evidence)
            return parent
        same = [r for r in pool if r['layout'] == layout]
        if method == 'best':
            return max(same or pool, key=lambda r:r['reward'])
        if method == 'weighted':
            return rng.choices(pool, [r['reward']**2 * (4 if r in same else 1) for r in pool])[0]
        ranks = bm25(query, [r['tokens'] for r in pool])
        return max(zip(ranks,pool), key=lambda pair:pair[0]*(.5+pair[1]['reward']))[1]


def signature(base):
    from hashlib import sha256
    return sha256(base.encode()).hexdigest()


def request_from(code, portfolio=False):
    match = re.search(r'^# sim: (best|weighted|bm25)\b([^\n]{0,80})', code, re.M|re.I)
    if not match:
        return None
    if portfolio and match[1].lower() == 'bm25':
        from sim_portfolio import tokens
        words = tokens(match[2])
        words.pop('keywords', None)
        if not words:
            return None
        return ['bm25', ' '.join(words)]
    return [match[1].lower(), ' '.join(terms(match[2]))]
