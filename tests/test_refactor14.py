from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import learning
import mutation_trial
import refactor14 as r
import study_cards

FIXTURE = r"""
def accept_page(page):
    tags = page.find_all('p')
    return len(tags)>=4 and tags[1].find('a') is not None

def blocks(page):
    return page.find_all('p')[1:]

def headword(block):
    return block.get_text() if block.find('a') and block is block.find_parent('body').find_all('p')[1] else ''

def definition(group, word):
    return '\n\n'.join(normalize(t.get_text()) for t in group[1:] if normalize(t.get_text()))

def accept_entry(word, text, group, seen):
    return bool(word and text) and all(w!=word for w,d in seen)
"""


class Refactor(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.s = Mock(folder=self.root, winners={14:dict(replay='prior')},
                      models=['qwen','gemma4:e4b'],config=dict(sources={'14':'pin'}))
        self.s.research.cards = study_cards.Cards(self.root,None,learning.Policy())
        self.original = 'def extract(pages): return []'
        (self.root/'replay-14.txt').write_text(self.original)
        r.meta.save(self.root/'run.json',self.s.config)
        r.meta.save(self.root/'progress.json',dict(winners=self.s.winners))

    def test_reject_state_changes(self):
        self.assertEqual(len(r.parse(FIXTURE)),5)
        self.assertFalse(r.parse('def accept_entry(word,text,group,seen):\n seen.add(word)\n return True'))
        self.assertFalse(r.parse('def blocks(wrong): return []'))

    def run_phase(self,passed):
        good = (dict(passed=True,exact_entries=2),{})
        incomplete = FIXTURE.split('def accept_entry')[0]
        outputs = [(incomplete,{}),('',{}),(FIXTURE,{}),(FIXTURE,{})]
        with patch.object(r.sim,'generate',side_effect=outputs) as generate, \
             patch.object(r.meta,'evaluate',side_effect=[good]+[(dict(passed=passed,exact_entries=2),{})]*2), \
             patch.object(r.edits.trial,'execute',side_effect=lambda code,pages:
                          [[0,'ok','ok']] if 'before = str(pages)' in code else
                          ([] if len(pages)<3 else [1,2])):
            r.priority(self.s,True)
            self.assertEqual(generate.call_args_list[0].args[0],'gemma4:e4b')
            self.assertEqual(generate.call_args_list[2].args[0],'qwen')
            self.assertNotIn('def blocks',generate.call_args_list[2].args[1].split('Implement:\n')[1])
        self.assertEqual((self.root/'replay-14.txt').read_text(),self.original)
        return mutation_trial.prepare(self.root,'14',0)['books']['14']

    def test_handoff_and_resume(self):
        winner = self.run_phase(True)
        self.assertEqual(winner['winner'],'refactor-14.json')
        self.assertIn('def accept_entry',winner['code'])
        cards = self.s.research.cards
        self.assertEqual(len(cards.cards),5)
        cards.cards.clear()
        r.priority(self.s,False)
        self.assertEqual(len(cards.cards),5)
        self.assertIn('qwen',cards.cards[-5]['text'])
        self.assertTrue(cards.retrieve(10,'blocks','missing',random.Random(1)))
        self.assertIsNone(r.verified(self.root,'changed',self.original))
        self.assertIsNone(r.verified(self.root,'pin','another parser'))

    def test_failed_full_check_keeps_replay(self):
        self.assertEqual(self.run_phase(False)['winner'],'replay-14.txt')
        self.assertFalse(self.s.research.cards.cards)

    def test_stalled_helpers(self):
        draft = FIXTURE.replace('def headword(', 'def old_headword(').split('def accept_entry')[0]
        with patch.object(r.sim,'generate',return_value=(draft,{})), \
             patch.object(r.meta,'evaluate',return_value=(dict(passed=True,exact_entries=2),{})), \
             patch.object(r.edits.trial,'execute',side_effect=lambda code,pages:
                          [[0,'ok','ok']] if 'before = str(pages)' in code else
                          ([] if len(pages)<3 else [1,2])):
            r.priority(self.s,True)
        saved = r.verified(self.root,'pin',self.original)
        rows = list(r.meta.records(self.root/'refactor-14.jsonl'))
        self.assertEqual(len(rows),4)
        self.assertEqual(rows[-1]['draft'],draft)
        for role in r.FALLBACK:
            self.assertEqual(rows[-1]['rejected'][role],'missing function')
            self.assertEqual(saved['authors'][role],'harness fallback')
            self.assertIn('harness fallback',saved['cards'][role])

    def test_worker_contracts(self):
        if r.edits.trial.execute('def extract(pages): return []',[]) == 'worker failure':
            self.skipTest('isolated worker unavailable')
        parts = {**r.parse(FIXTURE), **r.FALLBACK}
        for role,code in parts.items():
            self.assertTrue(r.probe(role,code),role)
        code = r.assemble(dict(parts,normalize=r.edits.SEED['normalize']))
        self.assertEqual(r.edits.trial.execute(code,r.PAGES),
                         [[0,'Alpha A','first part\n\nlater'],[2,'Beta A','first part\n\nlater']])
        self.assertEqual(r.edits.trial.execute(code,r.PAGES[:2]),[])
