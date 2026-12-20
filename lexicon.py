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

from corrections import InvalidCorrections, apply_rules, load_rules
from ingestion_state import MANIFEST, ARTIFACTS, Stats, digest, measure, plan, signature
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
        docs.setdefault('review', [])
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


def ingest(path, wiki, *, adapter=None, report=None, force=False, dry_run=False, keep_original=False):
    sidecar = path.with_suffix('.json')
    if path.is_symlink() or sidecar.is_symlink() or wiki.is_symlink():
        raise ValueError('Symlinks are unsupported')
    profile = json.loads(sidecar.read_text(encoding='utf8')) if sidecar.exists() else {}
    if adapter:
        profile = {'adapter': adapter}
    dest = wiki / digest(path)
    if dest.is_symlink():
        raise ValueError('Invalid destination')
    rules = load_rules(dest)
    config = {'parser_profile': profile, 'corrections': rules} if rules else profile
    if keep_original:
        config = {'settings': config, 'keep_original': True}
    action, state = plan(dest, config, force)
    output = dest / 'entries.parquet'
    if action == 'verify' or (not dry_run and action in ('create', 'rebuild')):
        rows, documents = parse(path, profile)
        if rows[0]['source_id'] != dest.name:
            raise ValueError('Input changed during import')
        hits = apply_rules(rows, rules, key)
        if not keep_original:
            for row in rows:
                row.pop('definition_original', None)
        table = pa.Table.from_pylist(rows)
        markdown = {f'{part}.md': ('\n\n'.join(blocks) + '\n').encode('utf8')
                    for part, blocks in documents.items()}
        parser = rows[0].get('adapter', adapter or 'selectors')
        state = dict(parser=parser, signature=signature(parser, config), corrections=hits,
                     review=len(documents.get('review', [])))
        if action == 'verify':
            # Adopt old exports only after a content comparison. Never replace
            # a pre-existing, untracked export on the initial incremental run.
            matches = (all(not (dest / f).is_symlink() for f in ARTIFACTS)
                       and output.is_file() and pq.ParquetFile(output).read().equals(table)
                       and all((dest / f).is_file() and (dest / f).read_bytes() == data
                               for f, data in markdown.items())
                       and (not (dest / 'review.md').exists() or 'review.md' in markdown))
            action = 'adopt' if matches else 'protected'
        if not dry_run and action != 'protected':
            wiki.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=wiki) as tmp:
                stage = Path(tmp)
                if action != 'adopt':
                    pq.write_table(table, stage / output.name, compression='zstd',
                                   row_group_size=4096)
                    for name, data in markdown.items():
                        (stage / name).write_bytes(data)
                root = dest if action == 'adopt' else stage
                state['files'] = {f: digest(root / f) for f in [output.name, *markdown]}
                stamp = stage / MANIFEST
                stamp.write_text(json.dumps(state, indent=2) + '\n', encoding='utf8')
                if not dest.exists():
                    stage.rename(dest)
                else:
                    if action != 'adopt':
                        for name in state['files']:
                            (stage / name).replace(dest / name)
                        if 'review.md' not in markdown:
                            (dest / 'review.md').unlink(missing_ok=True)
                    stamp.replace(dest / MANIFEST)
    stats = measure(output) if output.is_file() else None
    if report is not None:
        report.update(action=action, source=dest.name, stats=stats,
                      corrections=state.get('corrections', 0) if state else 0,
                      parser=state['parser'] if state else 'pending',
                      review=state['review'] if state else None)
    return stats.entries if stats else 0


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


def show_stats(wiki):
    total = Stats()
    count = failed = 0
    for file in sorted(wiki.glob('*/entries.parquet')):
        if not re.fullmatch('[0-9a-f]{64}', file.parent.name):
            continue
        label = file.parent.name[:10]
        try:
            if file.parent.is_symlink():
                raise ValueError('Symlinked source')
            stats = measure(file)
        except (OSError, ValueError, KeyError):
            print(f'Source {label}: cannot read Parquet', file=sys.stderr)
            failed += 1
            continue
        print(f'Source {label} | {stats}')
        total.add(stats)
        count += 1
    print(f'Total for {count} distinct Parquet files | {total}')
    return int(bool(failed))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='action', required=True)
    ingest_cmd = commands.add_parser('ingest')
    ingest_cmd.add_argument('--keep-original', action='store_true',
                            help='Retain definition_original when cleanup or rules supply it')
    ingest_cmd.add_argument('--force', action='store_true', help='Rebuild even modified outputs')
    ingest_cmd.add_argument('--dry-run', action='store_true', help='Preview and measure current files')
    selection = ingest_cmd.add_mutually_exclusive_group()
    selection.add_argument('--book', type=int, help='Rebuild a single 1-based inbox number')
    selection.add_argument('--first-linked', action='store_true',
                            help='Only the first EPUB, using its linked paragraph index')
    commands.add_parser('references', help='Build local cross-reference and citation candidates')
    commands.add_parser('layout')
    commands.add_parser('stats', help='Measure existing Parquet files without opening EPUBs')
    commands.add_parser('lookup').add_argument('word')
    args = cli.parse_args()
    wiki = DATA / 'wiki'
    if DATA.is_symlink() or wiki.is_symlink():
        cli.error('Refusing symlinked storage')
    if args.action == 'references':
        from lexicon_refs import scan
        counts = scan(wiki)
        print(f"Candidates: {counts['see']} see, {counts['see_also']} see also, "
              f"{counts['citation']} citations")
        return 0
    if args.action == 'stats':
        return show_stats(wiki)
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
    selected = list(enumerate(inbox, 1))
    total, seen, actions = Stats(), set(), Counter()
    if args.action == 'ingest':
        if args.first_linked:
            selected = selected[:1]
        if args.book is not None:
            if not 1 <= args.book <= len(inbox):
                cli.error('--book must be an existing 1-based inbox number')
            selected = [selected[args.book - 1]]
        if args.dry_run:
            print('Dry run. Counts and sizes describe current files only.')
    for count, path in selected:
        try:
            if args.action == 'layout':
                print(f'Book {count}: {layout(path, wiki)} chapters')
            else:
                adapter = 'linked-index' if args.first_linked else None
                report = {}
                ingest(path, wiki, adapter=adapter, report=report,
                       keep_original=args.keep_original, dry_run=args.dry_run,
                       force=args.force or args.book is not None)
                action, stats = report['action'], report['stats']
                actions[action] += 1
                if action == 'protected':
                    failures += 1
                if stats and report['source'] not in seen:
                    total.add(stats)
                    seen.add(report['source'])
                details = str(stats) if stats else 'no existing Parquet'
                review = f" | {report['review']} review candidates" if report['review'] else ''
                if report['corrections'] and not args.dry_run:
                    review += f" | {report['corrections']} correction matches"
                print(f"Book {count} [{action}] {report['parser']} | {details}{review}", flush=True)
        except Exception as exc:
            failures += 1
            reason = {InvalidCorrections: 'Check corrections.json for duplicate keys or invalid replacements.',
                      UnsupportedLayout: 'Unrecognized layout. Run layout and add a sidecar.',
                      FileNotFoundError: 'File moved during processing. Rerun ingest.',
                      BadZipFile: 'Invalid EPUB archive.',
                      json.JSONDecodeError: 'Invalid JSON in profile.',
                      ValueError: 'Incomplete entries or invalid profile. Check selectors and links.'}
            print(f"Book {count}: {reason.get(type(exc), type(exc).__name__)}", file=sys.stderr)
    if not count:
        print('No EPUBs found. Place files in data/ingest.')
    elif args.action == 'ingest':
        print(f"Total for {len(seen)} distinct Parquet files | {total}")
        print('  '.join(f'{k}={v}' for k, v in sorted(actions.items())))
        if actions['protected']:
            print('Protected exports differ from expected output. Back up edits before forcing a rebuild.')
        if failures:
            print(f'{failures} books need attention. Failed reads are excluded from totals.')
    return int(bool(failures))


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
