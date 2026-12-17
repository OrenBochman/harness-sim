import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

import dashboard
import experiment
import learning
import meta_trial
import parser_tokens as tokens
import sim_trial


DRAFT = "def accept_entry(word, text, group, seen): return bool(word)"
ROWS = [{'token':DRAFT[:-5]}, {'token':'word','top_logprobs':[
    {'token':'text','logprob':-1.0},{'token':'missing_name','logprob':-.2}]}, {'token':')'}]


class TestParserTokens(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.trial = tokens.TokenTrial(self.folder)

    def choose(self,arm,rows=ROWS,seen=None):
        return self.trial.select(DRAFT,rows,'accept_entry',learning.upgrade({}),
                                 1,{},'false positive',arm,42,seen or set())

    def test_real_helper_splice(self):
        for arm in tokens.ARMS:
            with self.subTest(arm=arm):
                candidate,info = self.choose(arm)
                if arm=='draft':
                    self.assertEqual(candidate,DRAFT)
                else:
                    self.assertEqual(candidate,DRAFT.replace('bool(word)','bool(text)'))
                    self.assertEqual(info['pool'],1)
                    self.assertEqual(info['change']['logprob'],-1)

    def test_missing_misaligned_duplicate(self):
        for rows in ([],ROWS[:-1]):
            self.assertIn('fallback',self.choose('spin',rows)[1])
        edit = tokens.edits.replacement('accept_entry',self.choose('spin')[0])
        seen = {(1,learning.key({'accept_entry':edit}))}
        self.assertEqual(self.choose('spin',seen=seen)[1]['pool'],0)
        self.assertFalse(tokens.plausible('def f(word): return word in None','accept_entry'))

    def test_other_book_only_in_multi(self):
        (self.folder/'4.code.txt').write_text(DRAFT)
        self.trial.success[2,'accept_entry'] = 4
        self.trial.failures[1,'accept_entry'].append(4)
        self.assertEqual(self.choose('spin')[1]['peers'],[])
        multi = self.choose('multi-spin')[1]
        self.assertEqual(multi['peers'],[2])
        self.assertEqual(multi['failures'],1)

    def test_ollama_options_are_opt_in(self):
        with patch.object(sim_trial.trial,'build_opener') as build:
            op = build.return_value.open
            op.return_value.__enter__.return_value.read.return_value = json.dumps(
                dict(response=DRAFT,logprobs=ROWS))
            for enabled in (False,True):
                _,usage = sim_trial.generate('local','synthetic',3,.5,logprobs=enabled)
                body = json.loads(op.call_args.args[0].data)
                self.assertEqual('logprobs' in usage,enabled)
                self.assertEqual(body.get('top_logprobs'),10 if enabled else None)

    def test_unsupported_logprobs_do_not_pause_the_study(self):
        from urllib.error import HTTPError
        import io
        failure = HTTPError('local',400,'bad request',{},io.BytesIO(b'logprobs unsupported'))
        with patch.object(sim_trial.trial,'request',side_effect=[failure,(DRAFT,{})]) as call:
            answer,usage = sim_trial.generate('local','prompt',42,.3,logprobs=True)
        self.assertEqual(answer,DRAFT)
        self.assertTrue(usage['probability_rejected'])
        self.assertNotIn('logprobs',call.call_args.kwargs)

    def test_trial_resume_and_cooperation(self):
        pages = [BeautifulSoup('<body><p><b>A</b> X</p><p><b>B</b> Y</p>'
                               '<p><b>Index</b></p></body>', 'html.parser').body]
        folder = self.folder/'study'
        folder.mkdir()
        (self.folder/'meta-latest').symlink_to(folder.name)
        (folder/'run.json').write_text(json.dumps(dict(meta=True,models=['qwen2.5-coder:7b'],
                                                       seconds=90,sources={'1':'synthetic'})))
        def respond(model,prompt,*args,**kwargs):
            if 'hypothesis=' in prompt:
                return 'hypothesis=bad label\ncoder=fix empty entries\nprobe=links',{}
            self.assertTrue(kwargs.get('logprobs'))
            if 'Return only def accept_page' in prompt:
                code = "def accept_page(page): return bool(page.find('p'))"
                rows = [{'token':code[:-4]},{'token':'p','top_logprobs':[dict(token='b',logprob=-1)]},
                        {'token':code[-3:]}]
                return code,dict(logprobs=rows,eval_count=10,done_reason='stop')
            return DRAFT,dict(logprobs=ROWS,eval_count=10,done_reason='stop')
        cli=['experiment','meta','--resume','--no-web','--attempts','2']
        with patch.object(dashboard,'ROOT',self.folder), \
                patch.object(meta_trial,'load_book',return_value=(pages,[(0,'A','X'),(0,'B','Y')])), \
                patch.object(sim_trial,'generate',side_effect=respond):
            for extra in [['--parser-tokens','trial','--collaboration','trial'],[]]:
                with patch('sys.argv',cli+extra):
                    self.assertEqual(experiment.main(),0)
            state = dashboard.snapshot()
        self.assertEqual(state['meta']['collaboration'],'trial')
        self.assertEqual(state['meta']['parser_tokens'],'trial')
        self.assertEqual(set(state['progress']['learning']['token_results']),set(tokens.ARMS))
        self.assertEqual(len(state['rows']),4)
        self.assertTrue(all('logprobs' not in r for r in state['rows']))
        self.assertTrue(any(r['token_trial'].get('change') for r in state['rows']))
