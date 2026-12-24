import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import experiment
import function_edits as edits
import meta_trial as meta
from meta_memory import records

HTML = ['<body><p>Foreword</p></body>',
        '<body><p><b>A</b> red</p><p>blue</p><p><b>B</b> green</p></body>',
        '<body><dt>C</dt><dd>white</dd></body>']
EXPECTED = [(1,'A','red\n\nblue'), (1,'B','green'), (2,'C','white')]
TASK = HTML, EXPECTED, meta.sim.words(EXPECTED)


class TestFunctions(TestCase):
    def test_decomposition(self):
        self.assertTrue(meta.evaluate(edits.assemble(edits.SEED),TASK)[0]['passed'])
        before = edits.measure(edits.SEED,TASK)
        self.assertEqual(before['exact'],3)
        for role in edits.SEED:
            self.assertEqual(edits.reject(edits.SEED,role,TASK,before)[0],None)

    def test_only_target(self):
        for code in ('def blocks(page): return []', 'def headword(): return 1',
                     '@dec\ndef headword(block): return block',
                     'def headword(block): return ""\nx=1','def headword('):
            self.assertIsNone(edits.replacement('headword',code))

    def test_regressions(self):
        before = edits.measure(edits.SEED,TASK)
        for name,code,reason in [
            ('normalize',"def normalize(text): return text",'contract'),
            ('headword',"def headword(block): return ''",'lost exact'),
            ('definition',"def definition(group, word): return None",'contract')]:
            parts = {**edits.SEED, name:code}
            self.assertIn(reason,edits.reject(parts,name,TASK,before)[0])

    def test_failed_edit_and_resume(self):
        args = ['experiment','meta','--functions','--no-web','--attempts','1','--model','gemma']
        pages = [BeautifulSoup(h,'html.parser').body for h in HTML]
        previous = os.umask(0o077)
        self.addCleanup(os.umask,previous)
        with TemporaryDirectory() as tmp, patch.object(dashboard,'ROOT',Path(tmp)), \
             patch.object(meta,'source_ids',return_value={'1':'a'}), \
             patch.object(meta,'load_book',return_value=(pages,EXPECTED)), \
             patch.object(meta.sim,'generate') as ask,patch.object(meta,'evaluate',wraps=meta.evaluate) as full:
            ask.side_effect = [(code,{'done_reason':'stop'}) for code in [
                'def extract(pages): return []',edits.SEED['definition'],
                "def definition(group, word): return 'wrong'"]]
            with patch('sys.argv',args):
                self.assertEqual(experiment.main(),0)
            self.assertEqual(full.call_count,0)
            with patch('sys.argv',['experiment','meta','--resume','--functions','--no-web','--attempts','2']):
                self.assertEqual(experiment.main(),0)
            self.assertEqual(full.call_count,1)
            root = Path(tmp)/'meta-latest'
            rows = list(records(root/'scores.jsonl'))
            self.assertTrue(rows[0]['fast_fail'])
            self.assertTrue(rows[1]['passed'])
            self.assertTrue(rows[2]['fast_fail'])
            self.assertEqual(rows[2]['base_id'],2)
            self.assertEqual(rows[0]['seed'],rows[1]['seed'])
            self.assertEqual((root/'winner-1.txt').read_text(),(root/'2.code.txt').read_text())
            self.assertEqual(json.loads((root/'progress.json').read_text())['fast_failures'],2)
            for call in ask.call_args_list:
                self.assertNotIn('Foreword',call.args[1])
                self.assertNotIn('red',call.args[1].split('Current helpers:')[0].split('Common elements:')[-1])
                self.assertEqual(call.args[-1],320)

    def test_handoff(self):
        import fcntl
        from threading import Thread
        from time import sleep
        from contextlib import nullcontext
        from argparse import Namespace
        args = Namespace(resume=True,handoff=True,functions=True,no_web=True,open=False,attempts=1)
        with TemporaryDirectory() as tmp, patch.object(dashboard,'ROOT',Path(tmp)), \
             patch.object(meta,'Study') as study:
            root = Path(tmp)
            folder = root/'study'
            folder.mkdir()
            (root/'meta-latest').symlink_to('study')
            (folder/'run.json').write_text('{"meta":true}')
            study.return_value.turn = 0
            study.return_value.summary.return_value = {}
            study.return_value.attempt.side_effect = lambda *_: setattr(study.return_value,'turn',1)
            signals = []
            def old_process():
                for _ in range(200):
                    if (folder/'STOP').is_file():
                        signals.append('stopped')
                        break
                    sleep(.01)
                fcntl.flock(lock,fcntl.LOCK_UN)
            with (root/'.meta.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                worker = Thread(target=old_process)
                worker.start()
                self.assertEqual(meta.run(args,lambda *_:nullcontext()),0)
                worker.join()
            self.assertEqual(signals,['stopped'])
            self.assertTrue(json.loads((folder/'run.json').read_text())['functions'])
            self.assertFalse((folder/'STOP').exists())
