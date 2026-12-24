"""Synthetic worker and scheduling tests. No book or model access."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import experiment
import function_edits as edits
import learning
from learning_trial import propose
import meta_trial
from parser_tokens import PAIRED, COMPARISON, TokenTrial
import sim_trial as sim


PREFIX = 'def accept_entry(word, text, group, seen): return '
DRAFT = PREFIX+'bool(word)'


def probabilities(*alts):
    return [dict(token=PREFIX),dict(token='bool',top_logprobs=[
        dict(token=alt,logprob=-i-1) for i,alt in enumerate(alts)]),dict(token='(word)')]


class TestConstrained(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.trial = TokenTrial(self.folder,True)
        self.parts = learning.upgrade({})

    def choose(self,arm,*alts):
        return self.trial.select(DRAFT,probabilities(*alts),'accept_entry',
                                 self.parts,1,{},'false positive',arm,42,set())

    def test_bad_type_does_not_replace_draft(self):
        control,info = self.choose('spin','len')
        self.assertIn('len(word)',control)
        self.assertNotIn('screens',info)
        for arm in PAIRED[4:]:
            text,info = self.choose(arm,'len')
            self.assertEqual(text,DRAFT)
            self.assertEqual(info['screens'][0]['error'],'contract: invalid return')
            self.assertNotIn('change',info)
            self.assertEqual(info['fallback'],'no viable alternative')

    def test_diverse_pool_recovers_valid_alternative(self):
        text,info = self.choose('constrained-spin','len','not')
        self.assertEqual(text,PREFIX+'not(word)')
        self.assertEqual(len(info['screens']),2)
        self.assertEqual(info['survival'],.5)
        edit = edits.replacement('accept_entry',text)
        self.assertEqual(info['screened'],learning.key({**self.parts,'accept_entry':edit}))

    def test_cap_and_no_extra_generation(self):
        with patch.object(sim,'generate',return_value=(DRAFT,dict(logprobs=probabilities(
                'len','int','str','not','float','sum','list')))) as generate, \
             patch.object(edits,'contract_error',return_value='contract: invalid return') as probe:
            choice,draws,_ = propose('model','test','accept_entry',self.parts,learning.Policy(),
                set(),1,42,.5,'constrained-fuzz',Counter(),(self.trial,{},'missing'))
        self.assertEqual(probe.call_count,4)
        self.assertEqual(generate.call_count,1)
        self.assertEqual(draws[0]['token_trial']['comparison'],COMPARISON)
        self.assertIsNotNone(choice)

    def test_protect_normalizer(self):
        code = "def normalize(text): return ' '.join(text.split()).replace('!', '')"
        parts = dict(self.parts,normalize=code)
        self.assertIsNone(edits.contract_error(parts,'normalize'))
        self.assertTrue(edits.contract_error(parts,'normalize',strict=True))

    def test_invalid_rewind_keeps_original(self):
        parts = dict(self.parts,accept_entry=DRAFT)
        replies = [(DRAFT,dict(logprobs=[])),(PREFIX+'len(word)',{})]
        with patch.object(sim,'generate',side_effect=replies):
            choice,draws,_ = propose('model','test','accept_entry',parts,learning.Policy(),
                set(),1,42,.5,'constrained-spin',Counter(),(self.trial,{},'missing'),1)
        self.assertIsNone(choice)
        self.assertEqual(draws[0]['rewinds'][0]['verdict'],'contract: invalid return')
        self.assertNotIn('recovered',draws[0]['token_trial'])

    def test_cli_crosses_resume_boundary(self):
        study = self.folder/'study'
        study.mkdir()
        (self.folder/'meta-latest').symlink_to('study')
        config = dict(meta=True,models=['qwen2.5-coder:7b'],seconds=90,sources={'1':'test'})
        (study/'run.json').write_text(json.dumps(config))
        pages = [BeautifulSoup('<body><p><b>A</b> X</p><p><b>B</b></p></body>','html.parser').body]
        def respond(model,prompt,*args,**kwargs):
            if 'hypothesis=' in prompt:
                return 'hypothesis=bad label',{}
            return DRAFT,dict(logprobs=probabilities('len','not'),eval_count=10,done_reason='stop')
        cli = ['experiment','meta','--resume','--no-web','--attempts']
        with patch.object(dashboard,'ROOT',self.folder), \
             patch.object(meta_trial,'load_book',return_value=(pages,[(0,'A','X')])), \
             patch.object(sim,'generate',side_effect=respond):
            for extra in [['1','--parser-tokens','trial'],['3','--parser-tokens','constrained'],['4']]:
                with patch('sys.argv',cli+extra):
                    self.assertEqual(experiment.main(),0)
            state = dashboard.snapshot()
        rows = state['analytics']['history']
        self.assertEqual(len(rows),8)
        self.assertNotIn('comparison',rows[0]['token_trial'])
        self.assertEqual({r['mutation'] for r in rows[1:]},set(PAIRED))
        self.assertTrue(all(r['token_trial']['comparison']==COMPARISON for r in rows[1:]))
        self.assertEqual(state['meta']['parser_tokens'],'constrained')
