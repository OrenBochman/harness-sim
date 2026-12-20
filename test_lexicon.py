import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import lexicon as lex


class TestLexicon(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wiki = self.root / 'wiki'

    def book(self, name, *pages):
        path = self.root / (name + '.epub')
        with ZipFile(path, 'w') as z:
            z.writestr('mimetype', 'application/epub+zip')
            z.writestr('META-INF/container.xml',
                       '<container><rootfiles><rootfile full-path="OPS/a.opf"/></rootfiles></container>')
            manifest, spine = [], []
            for i, body in enumerate(pages):
                manifest.append(f'<item id="x{i}" href="p%20{i}.xhtml" media-type="application/xhtml+xml"/>')
                spine.append(f'<itemref idref="x{i}"/>')
                z.writestr(f'OPS/p {i}.xhtml', '<html><body>' + body + '</body></html>')
            z.writestr('OPS/a.opf', '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
                       + ''.join(reversed(manifest)) + '</manifest><spine>' + ''.join(spine)
                       + '</spine></package>')
        return path

    def test_spine_and_same_page_matter(self):
        path = self.book('sample', '<h1>Start</h1>', '''<section><p>Preface</p>
           <dl><dt id="one">Crane</dt><dd>A bird</dd><dd>Long legs</dd></dl>
           <h2>More</h2><dl><dt>Crane</dt><dd>A machine</dd></dl>
           <p>Notes</p></section>''', '<h2>End</h2>')
        with patch.object(ZipFile, 'extractall', side_effect=AssertionError), \
             patch.object(ZipFile, 'extract', side_effect=AssertionError):
            self.assertEqual(lex.ingest(path, self.wiki), 2)
            lex.ingest(path, self.wiki)
        base, = self.wiki.iterdir()
        self.assertEqual((base / 'front.md').read_text().strip(), '# Start\n\nPreface')
        self.assertEqual((base / 'back.md').read_text().strip(), 'Notes\n\n## End')
        self.assertEqual((base / 'between.md').read_text().strip(), '## More')
        a, b = lex.lookup(self.wiki, ' CRANE ')
        self.assertEqual(a['story'][0]['text'], 'A bird\n\nLong legs')
        self.assertEqual(a['provenance']['anchor'], 'one')
        self.assertNotEqual(a['provenance']['page_id'], b['provenance']['page_id'])
        self.assertEqual(b['story'][0]['text'], 'A machine')

    def test_federation_and_profiles(self):
        a = self.book('first', '<div class="entry"><b>שלום</b><p class="def">Peace</p></div>')
        b = self.book('second', '<p><strong>Intro</strong> text</p>',
                      '<p><strong>שלום</strong> — Hello</p>')
        b.with_suffix('.json').write_text(json.dumps(dict(
            chapters='1.xhtml$', entry='p', headword='strong')))
        for path in (a, b):
            lex.ingest(path, self.wiki)
        self.assertEqual({p['story'][0]['text'] for p in lex.lookup(self.wiki, 'שלום')},
                         {'Peace', 'Hello'})

    def test_inline(self):
        p = self.book('inline', '<p><span class="hw">Élan</span>: momentum</p>')
        lex.ingest(p, self.wiki)
        page, = lex.lookup(self.wiki, 'E\u0301LAN')
        self.assertEqual(page['story'][0]['text'], 'momentum')

    def test_unknown_and_empty(self):
        for chapter in ('<p>Prose</p>', '<dl><dt>Missing</dt></dl>'):
            with self.assertRaises(ValueError):
                lex.ingest(self.book('unknown', chapter), self.wiki)
        self.assertFalse(self.wiki.exists())

    def test_remote_and_escape(self):
        for href in ['../../etc', 'http://localhost/file', '%2froot']:
            with self.assertRaises(ValueError):
                lex.member('OPS', href)

    def test_layout_excludes_text(self):
        path = self.book('private', '<p class="sense">Hidden definition</p>')
        self.assertEqual(lex.layout(path, self.wiki), 1)
        report = (self.wiki / 'private.layout.json').read_text()
        self.assertNotIn('Hidden', report)
        self.assertEqual(json.loads(report)[0]['tags']['p.sense'], 1)

    def test_batch_continues_past_bad_books(self):
        folder = self.root / 'ingest'
        folder.mkdir()
        (folder / 'a.epub').write_bytes(b'broken')
        self.book('b', '<dl><dt>sky</dt><dd>blue</dd></dl>').rename(folder / 'b.EPUB')
        with patch.object(lex, 'DATA', self.root), patch('sys.argv', ['lexicon', 'ingest']), \
             patch('sys.stderr') as error:
            self.assertEqual(lex.main(), 1)
            self.assertNotIn('a.epub', str(error.write.call_args_list))
        self.assertEqual(len(list(lex.lookup(self.wiki, 'sky'))), 1)

    def test_linked_index(self):
        path = self.book('linked', '''
            <p>Preface</p>
            <p><a href="#alpha">Alpha</a></p>
            <p><a href="#beta">Beta</a></p>
            <p><a href="#beta">Beta variant</a></p>
            <p><a href="p%201.xhtml#gamma">Gamma</a></p>
            <p>Navigation</p>
            <p><a href="p%201.xhtml#end">Appendix</a></p>
            <p id="alpha"><b>A</b></p><p><b>Alpha</b></p><p>First.</p>
            <p><b>Subsection</b></p><p>Also first.</p>
            <p><a id="beta"></a></p><p><b>Beta</b></p><p>Second.</p>''',
            '''<p>Across files.</p>
            <p id="gamma"><b>Gamma</b></p><p><b>continued</b></p><p>Third.</p>
            <p id="end"><b>Appendix</b></p><p>End notes.</p>''',
            '<h1>Notes</h1><ul><li>Last</li></ul>')
        self.assertEqual(lex.ingest(path, self.wiki, adapter='linked-index'), 4)
        report = {}
        self.assertEqual(lex.ingest(path, self.wiki, report=report), 4)
        self.assertEqual(report['parser'], 'linked-index')
        directory, = self.wiki.iterdir()
        rows = lex.pq.read_table(directory / 'entries.parquet').to_pylist()
        self.assertEqual(rows[0]['definition'], 'First.\n\nSubsection\n\nAlso first.')
        self.assertEqual(rows[1]['definition'], 'Second.\n\nAcross files.')
        self.assertEqual(rows[1]['definition'], rows[2]['definition'])
        self.assertEqual(rows[3]['definition'], 'Third.')
        self.assertEqual(rows[3]['heading_lines'], 2)
        self.assertEqual([r['shared_target'] for r in rows], [False, True, True, False])
        self.assertIn('Preface', (directory / 'front.md').read_text())
        self.assertNotIn('First.', (directory / 'front.md').read_text())
        self.assertIn('End notes.', (directory / 'back.md').read_text())
        self.assertIn('Last', (directory / 'back.md').read_text())
        self.assertEqual(len(list(lex.lookup(self.wiki, 'beta variant'))), 1)

    def test_linked_profile_rejects_no_index(self):
        path = self.book('no-links', '<p>Plain text</p>')
        with self.assertRaises(ValueError):
            lex.ingest(path, self.wiki, adapter='linked-index')

    def test_automatic_layouts(self):
        formats = {
            'headings': '<h2>Term {}</h2><p>A meaning</p>',
            'paired-blocks': '<p>Term {}:</p><div class="body"><p>A meaning</p></div>',
            'inline': '<p><span class="term">Term {}</span> A meaning</p>',
        }
        for mode, template in formats.items():
            with self.subTest(mode=mode):
                page = ''.join(template.format(f'{i:02}') for i in range(20))
                path = self.book(mode, '<p>Opening</p>', page, '<p>Closing</p>')
                rows, docs = lex.parse(path, {})
                self.assertEqual(len(rows), 20)
                self.assertEqual(rows[0]['adapter'], mode)
                self.assertEqual(rows[0]['headword'], 'Term 00')
                self.assertEqual(rows[-1]['definition'], 'A meaning')
                self.assertEqual(docs['front'], ['Opening'])
                self.assertEqual(docs['back'], ['Closing'])

    def test_document_per_word(self):
        pages = [f'<div class="title">Term {i:02}</div><div class="body">Body</div>'
                 for i in range(12)]
        rows, _ = lex.parse(self.book('many', *pages), {})
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]['adapter'], 'sibling-divs')

    def test_incomplete_entries_go_to_review(self):
        page = ''.join(f'<p><strong>Term {i:02}</strong> Meaning</p>' for i in range(20))
        path = self.book('gaps', page + '<p><strong>Term 21</strong></p>')
        rows, docs = lex.parse(path, {})
        self.assertEqual(len(rows), 20)
        self.assertEqual(len(docs['review']), 1)
        self.assertIn('Term 21', docs['review'][0])

    def test_incremental_adoption_and_edits(self):
        path = self.book('old', '<dl><dt>Cat</dt><dd>A small animal</dd></dl>')
        report = {}
        lex.ingest(path, self.wiki, report=report, dry_run=True)
        self.assertEqual(report['action'], 'create')
        self.assertFalse(self.wiki.exists())
        lex.ingest(path, self.wiki)
        dest, = self.wiki.iterdir()
        output = dest / 'entries.parquet'
        before = output.stat().st_mtime_ns
        stamp = dest / 'ingest.json'
        stamp.unlink()
        lex.ingest(path, self.wiki, report=report, dry_run=True)
        self.assertEqual(report['action'], 'adopt')
        self.assertFalse(stamp.exists())
        lex.ingest(path, self.wiki, report=report)
        self.assertTrue(stamp.exists())
        self.assertEqual(output.stat().st_mtime_ns, before)
        with patch.object(lex, 'parse', side_effect=AssertionError):
            lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'skip')
        self.assertEqual(report['stats'].size, output.stat().st_size)
        self.assertEqual(report['stats'].words, 3)
        self.assertEqual(output.stat().st_mtime_ns, before)
        note = dest / 'front.md'
        note.write_text('Edited locally')
        lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'protected')
        self.assertEqual(note.read_text(), 'Edited locally')
        lex.ingest(path, self.wiki, force=True, dry_run=True, report=report)
        self.assertEqual(report['action'], 'rebuild')
        self.assertEqual(note.read_text(), 'Edited locally')
        lex.ingest(path, self.wiki, force=True)
        self.assertNotEqual(note.read_text(), 'Edited locally')

    def test_invalidates_only_relevant_version_and_profile(self):
        import ingestion_state
        path = self.book('version', '<dl><dt>Alpha</dt><dd>First</dd></dl>')
        report = {}
        lex.ingest(path, self.wiki)
        with patch.dict(ingestion_state.VERSIONS, {'inline': 99}):
            lex.ingest(path, self.wiki, report=report)
            self.assertEqual(report['action'], 'skip')
        with patch.dict(ingestion_state.VERSIONS, {'selectors': 99}):
            lex.ingest(path, self.wiki, report=report, dry_run=True)
            self.assertEqual(report['action'], 'rebuild')
        path.with_suffix('.json').write_text('{"entry":"dt"}')
        lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'rebuild')
        dest, = self.wiki.iterdir()
        (dest / 'back.md').unlink()
        lex.ingest(path, self.wiki, report=report)
        self.assertTrue((dest / 'back.md').exists())

    def test_cli_selection_and_global_totals(self):
        import io
        inbox = self.root / 'ingest'
        inbox.mkdir()
        for name, term, desc in [('a', 'CAT', "It's long-haired."), ('b', 'cat', 'חתול אחד')]:
            self.book(name, f'<dl><dt>{term}</dt><dd>{desc}</dd></dl>').rename(inbox / (name + '.epub'))
        def run(*args):
            with patch.object(lex, 'DATA', self.root), patch('sys.stdout', new_callable=io.StringIO) as out, \
                 patch('sys.argv', ['lexicon', 'ingest', *args]):
                self.assertEqual(lex.main(), 0)
                return out.getvalue()
        self.assertIn('2 entries | 1 distinct headwords | 4 definition words', run())
        self.assertIn('skip=2', run())
        self.assertIn('rebuild=2', run('--force', '--dry-run'))
        with patch.object(lex, 'parse', wraps=lex.parse) as parser:
            self.assertIn('Book 2 [rebuild]', run('--book', '2'))
            self.assertEqual(parser.call_count, 1)
            self.assertEqual(parser.call_args.args[0].stem, 'b')

    def test_stats_never_opens_epub_or_counts_originals(self):
        import io
        dest = self.wiki / ('a' * 64)
        dest.mkdir(parents=True)
        table = lex.pa.Table.from_pylist([dict(lookup_key='one', definition='Two words',
                                              definition_original='These three excluded')])
        lex.pq.write_table(table, dest / 'entries.parquet')
        with patch.object(lex, 'DATA', self.root), patch('sys.argv', ['lexicon', 'stats']), \
             patch.object(lex, 'parse', side_effect=AssertionError), \
             patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(lex.main(), 0)
            self.assertIn('1 distinct headwords | 2 definition words', out.getvalue())

    def test_paged_plain_text(self):
        pages = ['<p>Introduction</p>']
        for letter in 'ABCDEF':
            html = f'<div class="page"></div><p>{letter}lpha0</p><p>42</p>'
            html += ''.join(f'<p> {letter}lpha{i}  A  meaning.</p>' for i in range(5))
            if letter == 'B':
                html += '<p>Unexpected  continuation.</p>'
            pages.append(html)
        pages.append('<div class="page"></div><p>Appendix</p>')
        path = self.book('plain', *pages)
        rows, docs = lex.parse(path, {})
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]['adapter'], 'paged-text')
        self.assertEqual(rows[0]['definition'], 'A meaning.')
        self.assertEqual(rows[9]['definition'], 'A meaning.\n\nUnexpected continuation.')
        self.assertEqual(len(docs['review']), 1)
        self.assertEqual(docs['front'], ['Introduction', 'Alpha0', '42'])
        self.assertEqual(docs['back'], ['Appendix'])
        self.assertNotIn('42', ''.join(row['definition'] for row in rows))

    def test_double_spaces_alone_are_insufficient(self):
        pages = ['<div></div><p>Unrelated heading</p>' +
                 ''.join(f'<p>{letter}lpha{i}  Sentence.</p>' for i in range(5))
                 for letter in 'ABCDEF']
        with self.assertRaises(lex.UnsupportedLayout):
            lex.parse(self.book('prose', *pages), {})

    def test_local_corrections(self):
        path = self.book('overrides', '<dl><dt>Term</dt><dd>First.</dd>'
                         '<dt>Wil iams</dt><dd>He cal s. Recall cal sX.</dd></dl>')
        lex.ingest(path, self.wiki)
        dest, = self.wiki.iterdir()
        rules = dest / 'corrections.json'
        rules.write_text(json.dumps({'headword': {'Wil iams': 'Williams'},
                                     'definition': {'cal s': 'calls', 'calls': 'phones'}}))
        report = {}
        lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'rebuild')
        self.assertEqual(report['corrections'], 2)
        page, = lex.lookup(self.wiki, 'williams')
        self.assertEqual(page['story'][0]['text'], 'He calls. Recall cal sX.')
        rows = lex.pq.read_table(dest / 'entries.parquet').to_pylist()
        self.assertEqual(rows[1]['headword_original'], 'Wil iams')
        self.assertNotIn('definition_original', rows[1])
        lex.ingest(path, self.wiki, report=report, keep_original=True)
        rows = lex.pq.read_table(dest / 'entries.parquet').to_pylist()
        self.assertEqual(rows[1]['definition_original'], 'He cal s. Recall cal sX.')
        lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'rebuild')
        self.assertNotIn('definition_original', lex.pq.read_schema(dest / 'entries.parquet').names)
        lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'skip')
        rules.write_text('{"definition":{"x":"y","x":"z"}}')
        with self.assertRaises(lex.InvalidCorrections):
            lex.ingest(path, self.wiki)
        rules.unlink()
        lex.ingest(path, self.wiki, report=report)
        self.assertEqual(report['action'], 'rebuild')
        self.assertEqual(len(list(lex.lookup(self.wiki, 'Wil iams'))), 1)

    def test_toc_chapters(self):
        toc = ''.join(f'<p><a href="#{i}"><span class="label">Item {i}</span></a></p>' for i in range(14))
        pages = [f'<div><p> </p><p><a href="#toc">Item {i}</a></p><p>First</p>'
                 '<p>Next <a href="#other">link</a></p></div>' for i in range(14)]
        path = self.book('chapters', '<p>Intro</p>', toc, *pages, '<p>End</p>')
        rows, docs = lex.parse(path, {})
        self.assertEqual(len(rows), 14)
        self.assertEqual(rows[0]['adapter'], 'toc-chapters')
        self.assertEqual(rows[0]['member'], 'OPS/p 2.xhtml')
        self.assertEqual(rows[-1]['definition'], 'First\n\nNext link')
        self.assertIn('Intro', docs['front'][0])
        self.assertIn('End', docs['back'][0])
        from auto_lexicon import toc_chapters
        for bad in ('<p><a href="#">Other</a></p><p>Text</p>',
                    '<p>Item 13</p><p>Text</p>', '<p><a href="#">Item 13</a></p>'):
            with ZipFile(self.book('bad', toc, *pages[:-1], bad)) as z:
                self.assertEqual(toc_chapters(list(lex.chapters(z, keep_links=True))), [])

    def test_reference_queue(self):
        from lexicon_refs import scan
        path = self.book('refs', '<dl><dt>One</dt><dd>See Two. See also Three. '
                         'See Unknown. (Smith, 2001) [4]</dd>'
                         '<dt>Two</dt><dd>First</dd><dt>Two</dt><dd>Second</dd>'
                         '<dt>Three</dt><dd>Third</dd></dl>')
        lex.ingest(path, self.wiki)
        self.assertEqual(scan(self.wiki), {'see': 2, 'see_also': 1, 'citation': 2})
        rows = lex.pq.read_table(self.wiki / 'references.parquet').to_pylist()
        self.assertEqual([r['status'] for r in rows],
                         ['ambiguous', 'unique', 'unresolved', 'unverified', 'unverified'])
        self.assertEqual(len(rows[0]['target_ids']), 2)
        self.assertEqual(len(list(lex.lookup(self.wiki, 'two'))), 2)
