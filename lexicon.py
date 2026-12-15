"""Local EPUB lexicons. Run as a human, outside the agent sandbox."""
import argparse
from collections import Counter
import hashlib
import json
import os
import posixpath
import re
import sys
import tempfile
import unicodedata
import warnings
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from auto_lexicon import detect, extract, UnsupportedLayout

import pyarrow as pa
import pyarrow.parquet as pq
from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from defusedxml.ElementTree import fromstring
from markdownify import markdownify

DATA = Path(__file__).resolve().parent / 'data'
DEFAULT = {'entry': '.entry, .lexentry, [epub\\:type~="glossdef-entry"], [role="doc-glossaryentry"]',
           'headword': '.headword, .hw, .lemma, dfn, h2, h3, h4, strong, b',
           'definition': '.definition, .def, .meaning, dd'}


def key(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def member(base, href):
    uri = urlsplit(href)
    name = posixpath.normpath(posixpath.join(base, unquote(uri.path)))
    if uri.scheme or uri.netloc or name.startswith(('/', '../')) or name == '..':
        raise ValueError('Invalid EPUB member')
    return name


def chapters(book, *, keep_links=False):
    """Follow container → OPF → spine. Never materialize a ZIP member on disk."""
    remaining = 512 * 1024**2

    def read(name):
        nonlocal remaining
        info = book.getinfo(name)
        remaining -= info.file_size
        if remaining < 0 or info.file_size > 32 * 1024**2 or info.flag_bits & 1:
            raise ValueError('Oversize or encrypted member')
        return book.read(info)

    container = fromstring(read('META-INF/container.xml'))
    package = member('', container.find('.//{*}rootfile').attrib['full-path'])
    root = fromstring(read(package))
    items = {i.get('id'): i for i in root.findall('./{*}manifest/{*}item')}
    for ref in root.findall('./{*}spine/{*}itemref'):
        item = items[ref.attrib['idref']]
        if item.get('media-type') not in ('application/xhtml+xml', 'text/html'):
            continue
        name = member(posixpath.dirname(package), item.attrib['href'])
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', XMLParsedAsHTMLWarning)
            soup = BeautifulSoup(read(name), 'html.parser', from_encoding='utf-8')
        for tag in soup.select('script, style, head, iframe, object'):
            tag.decompose()
        for tag in soup.select('img' if keep_links else 'img, a'):
            tag.attrs = {}
            tag.unwrap()
        yield name, soup.body or soup


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def split_document(body, profile):
    """Mark entry boundaries before converting the surrounding prose."""
    cfg = DEFAULT | profile
    entries = body.select(cfg['entry'])
    if not entries and 'entry' not in profile:
        entries = body.select('dl > dt')
    if not entries and 'entry' not in profile:
        entries = body.select('p:has(> .headword:first-child), p:has(> .hw:first-child)')
    markers = {}
    selected = {id(node) for node in entries}
    if any(id(parent) in selected for node in entries for parent in node.parents):
        raise ValueError('Overlapping entry containers')
    for node in entries:
        if not node.parent:
            raise ValueError('Nested entry containers')
        if node.name == 'dt':
            word = text(node)
            pieces = []
            while (other := node.find_next_sibling()) and other.name == 'dd':
                pieces.append(text(other))
                other.extract()
            definition = '\n\n'.join(pieces)
        else:
            head = node.select_one(cfg['headword'])
            if head is None:
                raise ValueError('Missing headword')
            word = text(head)
            head.extract()
            defs = node.select(cfg['definition'])
            if 'definition' in profile and not defs:
                raise ValueError('Missing definition')
            if defs:
                chosen = {id(d) for d in defs}
                definition = '\n\n'.join(text(d) for d in defs
                                          if not any(id(p) in chosen for p in d.parents))
            else:
                definition = text(node)
            definition = definition.lstrip(' \t:–—')
        if not word or not definition:
            raise ValueError('Empty headword or definition')
        anchor = node.get('id', '')
        marker = BeautifulSoup('<hr>', 'html.parser').hr
        markers[id(marker)] = (word, definition, anchor)
        node.replace_with(marker)

    # Only descend through containers split by an entry, keeping complete
    # paragraphs and headings intact on either side of a boundary.
    parents = {id(p) for tag in body.find_all('hr') if id(tag) in markers for p in tag.parents}

    def visit(node):
        if id(node) in markers:
            yield markers[id(node)]
        elif id(node) in parents:
            for child in node.children:
                yield from visit(child)
        else:
            yield node.output_ready() if not isinstance(node, Tag) else str(node)

    buffer = []
    for event in visit(body):
        if isinstance(event, str):
            buffer.append(event)
        else:
            yield ''.join(buffer)
            buffer.clear()
            yield event
    yield ''.join(buffer)


def automatic(path, source):
    from linked_index import indexed_rows
    with ZipFile(path) as book:
        pages = list(chapters(book, keep_links=True))
    # Preserve the existing explicit semantic markup parser on ordinary books.
    if any(body.select_one(DEFAULT['entry'] + ', dl > dt, p > .hw, p > .headword')
           for _, body in pages):
        return None
    mode, candidates = detect(pages)
    if mode == 'linked-index':
        rows, docs = indexed_rows(pages, source, path.name, member)
    else:
        records, docs = extract(pages, mode, candidates)
        docs['review'] = []
        rows = []
        for c, node, word, definition in records:
            if not word or not definition:
                docs['review'].append(f'Chapter {c+1} · missing field\n\n{word}\n\n{definition}')
                continue
            number = len(rows) + 1
            rows.append(dict(source_id=source, source=path.name, ordinal=number,
                             page_id=f'{source}/{number}', member=pages[c][0],
                             anchor=node.get('id', ''), headword=word,
                             lookup_key=key(word), definition=definition))
        if not rows or len(rows) < .9 * len(records):
            raise UnsupportedLayout('Too few complete entries')
    for row in rows:
        row['adapter'] = mode
    return rows, docs


def parse(path, profile):
    if not profile:
        with path.open('rb') as fh:
            digest = hashlib.file_digest(fh, 'sha256').hexdigest()
        result = automatic(path, digest)
        if result is not None:
            return result
    if profile == {'adapter': 'linked-index'}:
        from linked_index import indexed_rows
        with path.open('rb') as fh:
            source = hashlib.file_digest(fh, 'sha256').hexdigest()
        with ZipFile(path) as book:
            return indexed_rows(chapters(book, keep_links=True), source, path.name, member)
    if set(profile) - {'entry', 'headword', 'definition', 'chapters'}:
        raise ValueError('Unknown rule')
    pattern = re.compile(profile.get('chapters', '.*'))
    with path.open('rb') as fh:
        source = hashlib.file_digest(fh, 'sha256').hexdigest()
    rows, front, pending, between = [], [], [], []
    with ZipFile(path) as book:
        for name, body in chapters(book):
            events = split_document(body, profile) if pattern.search(name) else [str(body)]
            for event in events:
                if isinstance(event, str):
                    if event.strip():
                        md = markdownify(event, heading_style='ATX').strip()
                        if md:
                            pending.append(md)
                    continue
                (between if rows else front).extend(pending)
                pending.clear()
                word, definition, anchor = event
                number = len(rows) + 1
                rows.append(dict(source_id=source, source=path.name, ordinal=number,
                                 page_id=f'{source}/{number}', member=name, anchor=anchor,
                                 headword=word, lookup_key=key(word), definition=definition))
    if not rows:
        raise ValueError('No entries found. Supply a selector profile.')
    return rows, {'front': front, 'back': pending, 'between': between}


def layout(path, wiki):
    """Private structural report for local profile authoring. No book prose."""
    if path.is_symlink() or wiki.is_symlink():
        raise ValueError('Symlinks are unsupported')
    report = []
    with ZipFile(path) as book:
        for name, body in chapters(book):
            counts = Counter(tag.name + ''.join('.' + c for c in tag.get('class', []))
                             for tag in body.find_all(True))
            report.append(dict(member=name, tags=dict(counts.most_common(40))))
    wiki.mkdir(parents=True, exist_ok=True)
    target = wiki / (path.stem + '.layout.json')
    with tempfile.NamedTemporaryFile(mode='w', dir=wiki, delete=False) as out:
        json.dump(report, out, indent=2)
    Path(out.name).replace(target)
    return len(report)


def ingest(path, wiki, *, adapter=None, report=None):
    sidecar = path.with_suffix('.json')
    if path.is_symlink() or sidecar.is_symlink() or wiki.is_symlink():
        raise ValueError('Symlinks are unsupported')
    profile = json.loads(sidecar.read_text(encoding='utf8')) if sidecar.exists() else {}
    if adapter:
        profile = {'adapter': adapter}
    rows, documents = parse(path, profile)
    wiki.mkdir(parents=True, exist_ok=True)
    dest = wiki / rows[0]['source_id']
    if dest.is_symlink():
        raise ValueError('Invalid destination')
    with tempfile.TemporaryDirectory(dir=wiki) as tmp:
        stage = Path(tmp)
        pq.write_table(pa.Table.from_pylist(rows), stage / 'entries.parquet',
                       compression='zstd', row_group_size=4096)
        for part, blocks in documents.items():
            (stage / f'{part}.md').write_text('\n\n'.join(blocks) + '\n', encoding='utf8')
        if not dest.exists():
            stage.rename(dest)
        else:
            for artifact in stage.iterdir():
                artifact.replace(dest / artifact.name)
    if report is not None:
        report.update(parser=rows[0].get('adapter', adapter or 'selectors'),
                      review=len(documents.get('review', [])))
    return len(rows)


def lookup(wiki, word):
    """Federate independent Parquet sources into one page per matching sense."""
    for file in sorted(wiki.glob('*/entries.parquet')):
        if not re.fullmatch('[0-9a-f]{64}', file.parent.name):
            continue
        table = pq.read_table(file, filters=[('lookup_key', '=', key(word))])
        for row in table.to_pylist():
            yield dict(title=row['headword'],
                       story=[dict(type='paragraph', text=row['definition'], id=str(row['ordinal']))],
                       journal=[dict(type='create', item=dict(title=row['headword'])),
                                dict(type='add', item=dict(type='paragraph', text=row['definition'],
                                                          id=str(row['ordinal'])))],
                       provenance={k: row[k] for k in ('source', 'page_id', 'member', 'anchor')})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='action', required=True)
    ingest_cmd = commands.add_parser('ingest')
    ingest_cmd.add_argument('--first-linked', action='store_true',
                            help='Only the first EPUB, using its linked paragraph index')
    commands.add_parser('layout')
    commands.add_parser('lookup').add_argument('word')
    args = cli.parse_args()
    wiki = DATA / 'wiki'
    if DATA.is_symlink() or wiki.is_symlink():
        cli.error('Refusing symlinked storage')
    if args.action == 'lookup':
        print(json.dumps(list(lookup(wiki, args.word)), ensure_ascii=False, indent=2))
        return 0
    count = failures = 0
    inbox = []
    for folder in ('ingest', 'injest', 'injesr'):
        source = DATA / folder
        if source.is_symlink():
            cli.error('Refusing a symlinked inbox')
        inbox.extend(sorted(source.glob('*.[eE][pP][uU][bB]')))
    if args.action == 'ingest' and args.first_linked:
        inbox = inbox[:1]
    for count, path in enumerate(inbox, 1):
        try:
            if args.action == 'layout':
                print(f'Book {count}: {layout(path, wiki)} chapters')
            else:
                adapter = 'linked-index' if args.first_linked else None
                report = {}
                size = ingest(path, wiki, adapter=adapter, report=report)
                print(f"Book {count}: {size} entries ({report['parser']}), "
                      f"{report['review']} incomplete candidates", flush=True)
        except Exception as exc:
            failures += 1
            reason = {UnsupportedLayout: 'Unrecognized layout. Run layout and add a sidecar.',
                      FileNotFoundError: 'File moved during processing. Rerun ingest.',
                      BadZipFile: 'Invalid EPUB archive.',
                      json.JSONDecodeError: 'Invalid JSON in profile.',
                      ValueError: 'Incomplete entries or invalid profile. Check selectors and links.'}
            print(f"Book {count}: {reason.get(type(exc), type(exc).__name__)}", file=sys.stderr)
    if not count:
        print('No EPUBs found. Place files in data/ingest.')
    return int(bool(failures))


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
