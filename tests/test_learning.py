import unittest

import function_edits as edits
import meta_trial as meta
import learning as learn
from tests.test_function_edits import TASK


class TestLearning(unittest.TestCase):
    def test_upgrade_is_neutral(self):
        upgraded = learn.upgrade(edits.SEED)
        self.assertTrue(meta.evaluate(edits.assemble(upgraded),TASK)[0]['passed'])
        self.assertEqual(learn.key(upgraded),learn.key(edits.SEED))

    def test_filters_reject_pages_and_identical_pairs(self):
        parts = learn.upgrade(edits.SEED)
        parts['accept_page'] = 'def accept_page(page): return page.find("dt") is None'
        parts['accept_entry'] = 'def accept_entry(word, text, group, seen): return (word,text) not in seen'
        html = TASK[0]+TASK[0]
        self.assertEqual(meta.trial.execute(edits.assemble(parts),html),
                         [[1,'A','red\n\nblue'],[1,'B','green']])

    def test_filter_contract(self):
        for helper in ('accept_entry','accept_page'):
            with self.subTest(helper=helper):
                parts = learn.upgrade(edits.SEED)
                parts[helper] = parts[helper].replace('True','1')
                self.assertIn('contract',edits.reject(parts,helper,TASK,{})[0])

    def test_pressure(self):
        self.assertGreater(learn.temperature(8),learn.temperature(0))
        self.assertLessEqual(learn.temperature(100),1.1)

    def test_no_credit_for_standing_still(self):
        for score in [0,.4,1]:
            self.assertEqual(learn.gain(score,score),0)
        self.assertEqual(learn.gain(.8,.7),0)
        self.assertGreater(learn.gain(.8,.81),0)

    def test_function_identity(self):
        p = learn.upgrade(edits.SEED)
        q = {**p,'normalize':'# note\n'+p['normalize']}
        self.assertEqual(learn.key(p),learn.key(q))
        q['accept_page'] = 'def accept_page(page): return False'
        self.assertNotEqual(learn.key(p),learn.key(q))


class TestPolicy(unittest.TestCase):
    def test_dpp_ignores_same_syntax(self):
        policy = learn.Policy()
        seed = edits.SEED['normalize']
        choice = policy.pick([dict(edit=seed),dict(edit='def normalize(text): return text.strip()')],seed)
        self.assertIn('strip()',choice['edit'])

    def test_value_learns_direction(self):
        model = learn.Linear()
        x = learn.vector(learn.ast_features(edits.SEED['blocks']))
        model.update(x,.4)
        self.assertGreater(model.predict(x),0)
        model.update(x,-1)
        self.assertLess(model.predict(x),0)

    def test_structural_probe_has_no_content(self):
        from bs4 import BeautifulSoup
        pages = [BeautifulSoup('<body><p class="secret"><a href="secret">secret</a></p></body>',
                               'html.parser').body]
        for kind in learn.PROBES:
            with self.subTest(kind=kind):
                probe = learn.probe(pages,kind)
                self.assertNotIn('secret',str(probe))
                self.assertTrue(probe)

    def test_recovery(self):
        from urllib.error import HTTPError
        from unittest.mock import patch
        import ollama_recovery as recovery
        for code,retry in [(400,False),(404,False),(429,True),(500,True)]:
            with self.subTest(code=code):
                self.assertEqual(recovery.retryable(HTTPError('',code,'',{},None)),retry)
        with patch.object(recovery.subprocess,'run') as command,patch.object(recovery,'sleep'):
            command.return_value.returncode = 0
            self.assertTrue(recovery.recover(lambda message:None))
            self.assertIn('--no-ask-password',command.call_args.args[0])

    def test_review_limits_hypotheses(self):
        from study_cards import parse_review
        answer = 'action=split\nhypothesis=missing suffix\nhelper=normalize\nprobe=containers'
        self.assertEqual(parse_review(answer,'blocks')['split']['helper'],'normalize')
        self.assertNotIn('split',parse_review(answer.replace('normalize','exec'),'blocks'))


class TestStudy(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)/'study'
        self.folder.mkdir()
        self.config = dict(learn=True, functions=True, models=['qwen2.5-coder:7b'],
                           seconds=90,sources={'1':'test'})
        pages = [BeautifulSoup('<body><p><b>A</b> X</p><p><b>B</b> Y</p>'
                              '<p><b>Index</b></p></body>', 'html.parser').body]
        source = patch.object(meta,'load_book',return_value=(pages,[(0,'A','X'),(0,'B','Y')]))
        source.start()
        self.addCleanup(source.stop)
        self.answer = 'def accept_entry(word, text, group, seen): return bool(text)'

    def run_one(self, answer):
        from unittest.mock import patch
        study = meta.Study(self.folder,self.config,lambda *_:None)
        def reply(model,prompt,*args):
            if 'hypothesis=' in prompt:
                return 'hypothesis=index rows\ncoder=reject empty\nprobe=containers',{}
            if answer is None:
                role = prompt.split('Return only def ')[-1].split('(')[0]
                return learn.upgrade({})[role],{}
            return answer,{}
        with patch.object(meta.sim,'generate',side_effect=reply), \
             (self.folder/'scores.jsonl').open('a') as log, \
             (self.folder/'sim.jsonl').open('a') as events:
            study.attempt(log,events)
        return study

    def test_duplicate_never_runs_candidate(self):
        from unittest.mock import patch
        self.run_one(None)
        with patch.object(meta.trial,'execute',side_effect=AssertionError('duplicate executed')):
            study = self.run_one(None)
        self.assertEqual(study.last['error'],'duplicate AST')
        self.assertEqual(study.last['credit'],0)
        self.assertEqual(study.summary()['learning']['avoided']['duplicate AST'],6)

    def test_solve_and_rebuild(self):
        study = self.run_one(self.answer)
        self.assertTrue(study.last['passed'])
        self.assertGreater(study.last['improvement'],0)
        self.assertIn('Exact 2/2', (self.folder/'1.prompt.txt').read_text())
        restored = meta.Study(self.folder,self.config,lambda *_:None)
        self.assertEqual(study.summary()['learning'],restored.summary()['learning'])
        self.assertEqual(study.research.policy.code.weights,restored.research.policy.code.weights)
        self.assertEqual(restored.research.probes[1],'containers')

    def test_transfer_is_validated(self):
        self.config['sources']['2']='another'
        first = self.run_one(self.answer)
        self.assertNotIn(2,first.winners)
        second = self.run_one(self.answer)
        self.assertIn(2,second.winners)
        self.assertEqual(second.last['credit'],0)
        self.assertEqual(second.summary()['learning']['transfer_passes'],1)

    def test_identical_transfer_from_another_source_is_skipped(self):
        from unittest.mock import patch
        self.config['sources']['2']='another'
        self.run_one(self.answer)
        study = self.run_one(self.answer)
        restored = meta.Study(self.folder,self.config,lambda *_:None)
        restored.winners[3] = study.winners[1]
        with patch.object(meta,'evaluate',side_effect=AssertionError('duplicate transfer')):
            restored.research.transfer(2)
        self.assertEqual(restored.summary()['learning']['transfer_tests'],1)

    def test_card_delayed_credit_and_embedding_cache(self):
        from study_cards import Cards
        from unittest.mock import patch
        policy = learn.Policy()
        cards = Cards(self.folder,'model',policy)
        row = dict(book=1,helper='blocks',learning=True,improvement=0)
        cards.observe(dict(row,id=1,review={'coder':'check headings'}))
        cards.observe(dict(row,id=2,card_id=1))
        vector = cards.cards[1]['vector']
        self.assertEqual(policy.cards.predict(vector),0)
        cards.observe(dict(row,id=3,improvement=.1))
        self.assertGreater(policy.cards.predict(vector),0)
        with patch('study_cards.embed',return_value=[[.2,.8],[.1,.9]]) as embed:
            cards.batch(self.fail)
            restored = Cards(self.folder,'model',policy)
            self.assertEqual(cards.dense,restored.dense)
            embed.assert_called_once()

    def test_every_helper_has_a_passing_contract(self):
        parts = learn.upgrade({})
        before = edits.measure(parts,TASK)
        for role in parts:
            with self.subTest(helper=role):
                self.assertIsNone(edits.reject(parts,role,TASK,before)[0])
