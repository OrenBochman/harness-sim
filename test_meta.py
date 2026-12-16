import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import experiment
from meta_memory import bm25, terms, records
import meta_trial as meta


class TestMeta(TestCase):
    def test_retrieval_and_ucb(self):
        scores = bm25('headword link', [terms('headword link'),terms('table')])
        self.assertGreater(scores[0],scores[1])
        self.assertEqual(meta.select_ucb(['x','y'],{'x':[5,5], 'y':[0,0]}),'y')

    def test_resume(self):
        page = BeautifulSoup('<body><p>Private</p></body>', 'html.parser').body
        args = ['experiment','meta','--no-web','--attempts','1','--model','qwen35']
        previous = os.umask(0o077)
        self.addCleanup(os.umask,previous)
        with TemporaryDirectory() as tmp, patch.object(dashboard,'ROOT',Path(tmp)), \
             patch.object(meta,'source_ids',return_value={'1':'a','2':'b'}), \
             patch.object(meta,'load_book',return_value=([page], [(0,'Secret','Private')])), \
             patch.object(meta.sim,'generate') as ask, patch.object(meta.trial,'execute') as execute:
            old = Path(tmp)/'archive'
            old.mkdir()
            (old/'complete').write_text('1')
            (old/'initial.txt').write_text('structural summary')
            (old/'scores.jsonl').write_text('{"id":1,"returned":5,"reward":0.9}')
            (old/'1.code.txt').write_text('def extract(pages): return []')
            ask.return_value = ('def extract(pages): return []',dict(done_reason='stop'))
            execute.return_value = [[0,'Secret','Private']]
            with patch('sys.argv',args):
                self.assertEqual(experiment.main(),0)
            with patch('sys.argv',['experiment','meta','--resume','--no-web','--attempts','13']):
                self.assertEqual(experiment.main(),0)
            root = Path(tmp)/'meta-latest'
            rows = list(records(root/'scores.jsonl'))
            self.assertEqual(len(rows),14)
            self.assertEqual(rows[0]['parent'],'archive/1')
            self.assertEqual(rows[1]['seed'],rows[0]['seed'])
            self.assertNotEqual(rows[1]['tested'],rows[0]['tested'])
            self.assertEqual(len({r['model'] for r in rows}),2)
            self.assertEqual(len({r['book'] for r in rows}),2)
            self.assertEqual(json.loads((root/'progress.json').read_text())['solved'],2)
            for c in ask.call_args_list:
                self.assertNotIn('Private',c.args[1])
                self.assertNotIn('Secret',c.args[1])

    def test_unit_checks(self):
        result = meta.tests([[0,'a','one  two'],[1,'x','bad']],[(0,'a','one two')],{})
        self.assertEqual(result['whitespace_only'],1)
        self.assertEqual(result['extra'],1)

    def test_agent_suite(self):
        self.assertEqual(meta.requested_checks('# checks: extra first_ok anything'),
                         ['extra','first_ok'])
        self.assertEqual(meta.requested_checks('# checks: __import__("os")'),[])

    def test_local_reference(self):
        import lexicon
        import test_lexicon
        fixture = test_lexicon.TestLexicon()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        root = fixture.root
        (root/'ingest').mkdir()
        book = fixture.book('example','<dl><dt>A</dt><dd>B</dd></dl>')
        book = book.rename(root/'ingest'/book.name)
        lexicon.ingest(book,root/'wiki')
        with patch.object(meta.trial, 'DATA',root):
            ids = meta.source_ids('all')
            pages,expected = meta.load_book(1,ids['1'])
            self.assertEqual(len(pages),1)
            self.assertEqual(expected,[(0,'A','B')])
            with self.assertRaises(ValueError):
                meta.load_book(1,'changed')
