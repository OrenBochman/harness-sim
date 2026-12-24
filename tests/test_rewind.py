from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json

import learning
from learning_trial import propose
from parser_tokens import TokenTrial
import rewind
import sim_trial


ROLE = 'accept_entry'
HEAD = 'def accept_entry(word, text, group, seen):\n    return '
SOURCE = HEAD+'bool(word)'
ROWS = [{'token':HEAD}, {'token':'bool','top_logprobs':[
    {'token':'len','logprob':-1},{'token':'not','logprob':-2}]}, {'token':'(word)'}]


class TestRewind(unittest.TestCase):
    def run_case(self, answers, mode='spin', budget=2, source=SOURCE):
        counts = Counter()
        with TemporaryDirectory() as temp:
            trial = TokenTrial(Path(temp))
            context = trial,{},'false positive'
            def unchanged(*args):
                return answers[0][0],dict(positions=3,pool=0)
            with patch.object(trial,'select',side_effect=unchanged), \
                    patch.object(sim_trial,'generate',side_effect=answers) as calls:
                chosen,draws,rejects = propose('model','SIM suggestion #7',ROLE,
                    learning.upgrade({ROLE:source}),learning.Policy(),set(),1,42,.5,
                    mode,counts,context,budget)
        return chosen,draws[0],counts,calls

    def test_two_suffixes_then_fresh(self):
        replies = [(SOURCE,dict(logprobs=ROWS,eval_count=3)),
                   ('!',dict(eval_count=1)),('(text)',dict(eval_count=2))]
        chosen,draw,counts,calls = self.run_case(replies)
        self.assertIsNotNone(chosen)
        self.assertEqual([d['verdict'] for d in draw['rewinds']],['invalid','fresh'])
        self.assertEqual(draw['token_trial']['retry_tokens'],3)
        self.assertEqual(counts['eval_count'],6)
        self.assertEqual(counts['calls'],3)
        self.assertTrue(calls.call_args.kwargs['continuation'])
        self.assertIn('SIM suggestion #7',calls.call_args.args[1])
        self.assertNotEqual(*[s['branch']['prefix'] for s in draw['rewinds']])

    def test_near_edit_survives_exhaustion(self):
        original = HEAD+'bool(word) and bool(text) and bool(group) and (word,text) not in seen'
        near = original.replace('bool(text)','bool(word)')
        chosen,draw,counts,_ = self.run_case([(near,{}),(original,{})],source=original,budget=1)
        self.assertEqual(draw['token_trial']['trigger'],'near')
        self.assertEqual(counts['calls'],2)
        self.assertIsNotNone(chosen)
        self.assertEqual(draw['raw'],near)

    def test_no_probabilities_duplicate_and_control(self):
        for arm,budget,expected in [('spin',0,1),('draft',2,1),('fuzz',2,3)]:
            with self.subTest(arm=arm,budget=budget):
                chosen,draw,counts,_ = self.run_case([(SOURCE,{})]*expected,arm,budget)
                self.assertIsNone(chosen)
                self.assertEqual(draw['rejected'],'duplicate AST')
                self.assertEqual(counts['calls'],expected)

    def test_short_boundary_edit_is_not_rewound(self):
        result=rewind.classify(HEAD+'bool(text)',ROLE,learning.upgrade({ROLE:SOURCE}),
                               1,set(),[SOURCE])
        self.assertEqual(result[0],'fresh')

    def test_raw_transport(self):
        with patch.object(sim_trial.trial,'build_opener') as opener:
            send=opener.return_value.open
            send.return_value.__enter__.return_value.read.return_value='{"response":"(text)"}'
            sim_trial.generate('gemma4:e4b',HEAD,1,.5,continuation=True)
            payload=json.loads(send.call_args.args[0].data)
            self.assertTrue(payload['raw'])
            self.assertNotIn('think',payload)
            self.assertEqual(payload['prompt'],HEAD)
