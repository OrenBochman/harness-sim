"""Build a private review queue, without changing entry or lookup data."""
from collections import defaultdict, Counter
import os
import re
import tempfile
import unicodedata

import pyarrow as pa
import pyarrow.parquet as pq


SEE = re.compile(r'\b(see(?:\s+also)?)\s*:?\s+([^;.!?\n)\]]{1,120})(?=[;.!?\n)\]]|$)', re.I)
CITE = re.compile(r'\((?:[A-Z][\w’\x27-]+(?:\s+(?:and|&)\s+[A-Z][\w’\x27-]+)?'
                  r'(?: et al\.)?,?\s+(?:1[5-9]|20)\d{2}[a-z]?(?:,\s*pp?\.\s*\d+(?:[-–]\d+)?)?)\)'
                  r'|\[\d+(?:\s*[,–-]\s*\d+)*\]')
SCHEMA = pa.schema([
    ('page_id', pa.string()), ('kind', pa.string()), ('start', pa.int64()),
    ('end', pa.int64()), ('candidate', pa.string()), ('target_ids', pa.list_(pa.string())),
    ('status', pa.string()),
])


def candidates(page, definition, index):
    for match in SEE.finditer(definition):
        kind = 'see_also' if len(match[1].split()) == 2 else 'see'
        label = match[2].strip()
        if not label:
            continue
        key = ' '.join(unicodedata.normalize('NFKC', label).casefold().split())
        targets = [item for item in index.get(key, ()) if item != page]
        status = 'unresolved' if not targets else 'unique' if len(targets) == 1 else 'ambiguous'
        yield (page, kind, match.start(), match.end(), label, targets, status)
    for match in CITE.finditer(definition):
        yield (page, 'citation', match.start(), match.end(), match[0], [], 'unverified')


def scan(wiki):
    files = [f for f in sorted(wiki.glob('*/entries.parquet'))
             if re.fullmatch('[0-9a-f]{64}', f.parent.name)
             and not f.parent.is_symlink() and not f.is_symlink()]
    if not files:
        return Counter()
    index = defaultdict(list)
    for file in files:
        table = pq.ParquetFile(file).read(columns=['lookup_key', 'page_id'])
        for key, page in zip(*[col.to_pylist() for col in table.columns]):
            index[key].append(page)
    counts = Counter()
    with tempfile.TemporaryDirectory(dir=wiki) as tmp:
        output = os.path.join(tmp, 'references.parquet')
        with pq.ParquetWriter(output, SCHEMA, compression='zstd') as writer:
            for file in files:
                for batch in pq.ParquetFile(file).iter_batches(
                        batch_size=1024, columns=['page_id', 'definition']):
                    rows = []
                    for doc in batch.to_pylist():
                        for row in candidates(doc['page_id'], doc['definition'], index):
                            counts[row[1]] += 1
                            rows.append(dict(zip(SCHEMA.names, row)))
                    if rows:
                        writer.write_table(pa.Table.from_pylist(rows, schema=SCHEMA))
        os.replace(output, wiki / 'references.parquet')
    return counts
