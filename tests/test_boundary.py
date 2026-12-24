from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import experiment
import function_edits as edits
import learning
import meta_trial
import parser_tokens as tokens
from repair_value import Boundary, Value, frontier
import sim_trial as sim
from tests.test_function_edits import TASK

DRAFT = 'def accept_entry(word, text, group, seen): return bool(word)'
ROWS = [dict(token=DRAFT[:-5]),dict(token='word',top_logprobs=[
    dict(token='seen',logprob=-.1),dict(token='text',logprob=-3)]),dict(token=')')]


class TestBoundary(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.trial = tokens.TokenTrial(self.root,'boundary')

    def test_real_sample_rejects_bad_variant(self):
        parts = learning.upgrade({})
        before = edits.measure(parts,TASK)
        probe = Boundary(TASK,'accept_entry',before,self.trial.value)
        for kind in ('boundary-spin','pareto-spin'):
            probe.cache.clear()
            text,info = self.trial.select(DRAFT,ROWS,'accept_entry',parts,1,{},
                                          'false positive',kind,40,set(),probe)
            self.assertIn('bool(text)',text)
            self.assertCountEqual([v['error'] for v in info['boundary_checks']],
                                  [None,'lost exact entries'])
            self.assertEqual(probe.cache[info['screened']][1]['exact'],3)
            if kind=='pareto-spin':
                self.assertEqual(info['frontier'],1)

    def test_risk_and_tradeoffs(self):
        model = Value()
        row = dict(exact_entries=5,expected=10,precision=.5,recall=.6,definition_f1=.5)
        trade = dict(row,precision=.9,exact_entries=4)
        obj = model.outcome('blocks',row,row,row,trade)
        self.assertTrue(obj['regression'])
        self.assertFalse(obj['pareto'])
        self.assertEqual(obj['pairs'],-1)
        self.assertIsNone(model.outcome('blocks',row,row,row,dict(error='timeout')))
        model.observe('blocks',obj)
        f = model.predict('blocks',obj['sample'])
        self.assertGreater(f['risk'],.5)
        self.assertLess(f['exact'],0)
        self.assertGreater(f['precision'],0)
        self.assertEqual(model.predict('definition',obj['sample'])['observations'],0)
        self.assertTrue(model.outcome('blocks',row,row,row,dict(row,precision=.9))['pareto'])

    def test_frontier_trades_precision_for_recovery(self):
        v = dict(exact=0,precision=.1,recall=0,definition_f1=0,risk=.2)
        pool = [(dict(forecast=val),w) for w,val in enumerate([
            v,dict(v,precision=.9),dict(v,exact=.1,precision=0),
            dict(v,exact=.1,precision=0,risk=.5)])]
        best,size = frontier(pool)
        self.assertEqual(size,2)
        self.assertEqual(best,[pool[2]])

    def test_trial_resume_with_real_workers(self):
        study = self.root/'study'
        study.mkdir()
        (self.root/'meta-latest').symlink_to('study')
        (study/'run.json').write_text(json.dumps(dict(meta=True,models=['qwen2.5-coder:7b'],
                                                       seconds=90,sources={'1':'test'})))
        pages = [BeautifulSoup(s,'html.parser').body for s in TASK[0]]
        def reply(model,prompt,*args,**kwargs):
            if 'hypothesis=' in prompt:
                return 'hypothesis=filter',{}
            return DRAFT,dict(logprobs=ROWS,eval_count=10,done_reason='stop')
        with patch.object(dashboard,'ROOT',self.root), \
             patch.object(meta_trial,'load_book',return_value=(pages,TASK[1])), \
             patch.object(learning.Policy,'choose',return_value=('accept_entry','minimal','duplicate','duplicate')), \
             patch.object(sim,'generate',side_effect=reply):
            for args in [['1','--parser-tokens','constrained'],['6','--parser-tokens','boundary'],['7']]:
                with patch('sys.argv',['experiment','meta','--resume','--no-web','--attempts']+args):
                    self.assertEqual(experiment.main(),0)
            state = dashboard.snapshot()
        rows = state['analytics']['history']
        self.assertEqual(rows[0]['token_trial']['comparison'],tokens.COMPARISON)
        self.assertEqual({r['mutation'] for r in rows[1:]},set(tokens.EXTENDED))
        self.assertTrue(all(r['token_trial']['comparison']==tokens.BOUNDARY for r in rows[1:]))
        self.assertEqual(state['meta']['parser_tokens'],'boundary')
        for r in rows[1:]:
            if r['reject_stage']:
                self.assertNotIn('objectives',r['token_trial'])
            else:
                self.assertIn('actual',r['token_trial']['objectives'])
