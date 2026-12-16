"""Per-source incremental state and private, aggregate-only reporting."""
import hashlib
import json
import re
from dataclasses import dataclass, field

import pyarrow.parquet as pq

# Increment COMMON when the output schema/shared logic changes. Increment
# individual versions for adapter fixes that only invalidate one layout.
COMMON = 1
VERSIONS = {name: 1 for name in ('selectors', 'linked-index', 'headings',
                                'inline', 'paired-blocks', 'sibling-divs', 'paged-text', 'toc-chapters')}
VERSIONS['linked-index'] = 2
MANIFEST = 'ingest.json'
ARTIFACTS = {'entries.parquet', 'front.md', 'between.md', 'back.md', 'review.md'}
WORD = re.compile(r"[^\W_]+(?:[’'‐‑-][^\W_]+)*")


def digest(path):
    if path.is_symlink():
        raise ValueError('Symlinked artifact')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def signature(parser, profile):
    config = json.dumps(profile, sort_keys=True, separators=(',', ':')).encode()
    return [COMMON, VERSIONS[parser], hashlib.sha256(config).hexdigest()]


def plan(dest, profile, force):
    if not dest.exists():
        return 'create', None
    if force:
        return 'rebuild', None
    file = dest / MANIFEST
    if file.is_symlink():
        raise ValueError('Symlinked manifest')
    if not file.exists():
        return 'verify', None
    state = json.loads(file.read_text(encoding='utf8'))
    files = state['files']
    if (not isinstance(files, dict) or not files.keys() <= ARTIFACTS
            or not ARTIFACTS - {'review.md'} <= files.keys()
            or state['parser'] not in VERSIONS):
        raise ValueError('Invalid manifest')
    missing = False
    for name in ARTIFACTS:
        path = dest / name
        if path.is_symlink():
            raise ValueError('Symlinked artifact')
        if path.exists():
            if name not in files or digest(path) != files[name]:
                return 'protected', state
        elif name in files:
            missing = True
    if missing or signature(state['parser'], profile) != state['signature']:
        return 'rebuild', state
    return 'skip', state


@dataclass
class Stats:
    entries: int = 0
    words: int = 0
    size: int = 0
    heads: set = field(default_factory=set, repr=False)

    def add(self, other):
        self.entries += other.entries
        self.words += other.words
        self.size += other.size
        self.heads.update(other.heads)

    def __str__(self):
        return (f'{self.entries:,} entries | {len(self.heads):,} distinct headwords | '
                f'{self.words:,} definition words | {self.size:,} bytes '
                f'({self.size / 1048576:.2f} MiB)')


def measure(file):
    if file.is_symlink():
        raise ValueError('Symlinked Parquet')
    stats = Stats(size=file.stat().st_size)
    for batch in pq.ParquetFile(file).iter_batches(
            columns=['lookup_key', 'definition'], batch_size=1024):
        stats.entries += batch.num_rows
        stats.heads.update(batch.column(0).to_pylist())
        stats.words += sum(len(WORD.findall(d)) for d in batch.column(1).to_pylist())
    return stats
