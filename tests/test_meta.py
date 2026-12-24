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
    def test_live_harness_intervention_continues_after_hot_load(self):
        events = []
        class Solver:
            def hot_reload_from_patch(self, files):
                events.append(('hot_load', files))
                return True, 'loaded'
        class Loop:
            def complete_followup(self, sim_path, request_id):
                events.append(('complete', request_id))
        intervention = {
            'status': 'promoted', 'request_id': 'followup-1',
            'request_kind': 'integration_followup', 'files': ['solve_mode.py'],
            'restart_required': True,
        }
        reports = []
        result = meta.apply_live_harness_intervention(
            intervention, Solver(), Loop(), Path('/tmp/sim.jsonl'), 4, reports.append)
        self.assertFalse(result['restart_required'])
        self.assertEqual(result['hot_load_status'], 'loaded')
        self.assertEqual(events[0], ('hot_load', ['solve_mode.py']))
        self.assertEqual(events[1], ('complete', 'followup-1'))

    def test_failed_live_harness_reload_requests_process_handoff(self):
        events = []
        class Solver:
            def hot_reload_from_patch(self, files):
                events.append(('hot_load', files))
                return False, 'layout mismatch'
        class PatchAgent:
            def rollback(self, patch_id): events.append(('rollback', patch_id))
        class Loop:
            agent = PatchAgent()
            def record_rollback(self, *args): events.append(('record', args[1], args[4]))
        intervention = {
            'status': 'promoted', 'request_id': 'req', 'patch_id': 'patch',
            'files': ['solve_mode.py'], 'restart_required': True,
        }
        result = meta.apply_live_harness_intervention(
            intervention, Solver(), Loop(), Path('/tmp/sim.jsonl'), 8, lambda _: None)
        self.assertEqual(result['status'], 'promoted')
        self.assertTrue(result['restart_required'])
        self.assertEqual(result['hot_load_status'], 'handoff_required')
        self.assertEqual(result['disposition'], 'process_handoff')
        self.assertEqual(events, [('hot_load', ['solve_mode.py'])])

    def test_resume_process_command_preserves_run_and_remaining_budget(self):
        command = meta.resume_process_command(
            ['experiment.py', 'meta', '--attempts=12', '--open', '--no-web',
             '--harness-agent'],
            python='/venv/bin/python', script='/repo/experiment.py',
            remaining_attempts=7)
        self.assertEqual(command[:3], ['/venv/bin/python', '-Bu', '/repo/experiment.py'])
        self.assertIn('meta', command)
        self.assertIn('--resume', command)
        self.assertIn('--no-web', command)
        self.assertIn('--harness-agent', command)
        self.assertIn('--attempts=7', command)
        self.assertNotIn('--open', command)

    def test_failed_process_handoff_rolls_back_and_keeps_old_process(self):
        events = []
        class Solver:
            def hot_reload_from_patch(self, files): events.append(('reload', files))
        class Agent:
            def rollback(self, patch_id): events.append(('rollback', patch_id))
        class Loop:
            agent = Agent()
            def record_rollback(self, *args): events.append(('record', args[1], args[4]))
        intervention = {'status': 'promoted', 'request_id': 'req', 'patch_id': 'patch',
                        'files': ['harness_agent.py'], 'restart_required': True}
        result = meta.rollback_failed_process_handoff(
            intervention, Solver(), Loop(), Path('/tmp/sim.jsonl'), 8,
            'exec unavailable', lambda _: None)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertFalse(result['restart_required'])
        self.assertEqual(result['hot_load_status'], 'handoff_failed')
        self.assertIn(('rollback', 'patch'), events)
        self.assertTrue(any(event[0] == 'record' for event in events))

    def test_prompt_intervention_measurement_is_scoped_to_version(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            from harness.prompts import revision_id
            prompt_version = revision_id('coder', 'Use focused edits.')
            study = object.__new__(meta.Study)
            study.folder = folder
            from learning_ledgers import LearningLedger
            study.coder_learning = LearningLedger(folder/'coder-learning.jsonl', 'coder')
            study.harness_learning = LearningLedger(folder/'harness-learning.jsonl', 'harness')
            study.coder_learning.append('attempt', event_id='attempt:1', status='accepted',
                                        attempt_id=1, reward=.5, cost=1)
            study.coder_learning.append('attempt', event_id='attempt:2', status='rejected',
                                        attempt_id=2, reward=.4, cost=1)
            study.harness_learning.append(
                'intervention', event_id='prompt:one', status='promoted',
                request_id='request-one', patch_id='patch-one', attempt_id=1,
                request_count_before=1, prompt_role='coder', prompt_version=prompt_version,
                before_cohort={'n': 1, 'mean_reward': .5})
            (folder/'scores.jsonl').write_text(
                json.dumps({'id': 1, 'model': 'toy', 'passed': True, 'reward': .5,
                            'calls': [{'role': 'coder', 'prompt_version': 'builtin'}]}) + '\n' +
                json.dumps({'id': 2, 'model': 'toy', 'passed': False, 'reward': .4,
                            'calls': [{'role': 'coder', 'prompt_version': prompt_version}]}) + '\n',
                encoding='utf-8')

            study.close_intervention_measurements()
            followup = [row for row in study.harness_learning.rows()
                        if row.get('event') == 'intervention_followup'][-1]
            self.assertEqual(followup['prompt_sample_n'], 1)
            self.assertEqual(followup['prompt_passed'], 0)
            self.assertEqual(followup['prompt_missed'], 1)
            self.assertEqual(followup['prompt_cases'][0]['attempt_id'], 2)
            self.assertEqual(followup['prompt_version'], prompt_version)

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
            journal = Path(tmp)/'meta-latest/scores.jsonl'
            original = json.loads(journal.read_text())
            original.pop('credit_version')
            original.pop('pair_baseline')
            original['credit'] = 99
            journal.write_text(json.dumps(original)+'\n')
            with patch('sys.argv',['experiment','meta','--resume','--no-web','--attempts','13']):
                self.assertEqual(experiment.main(),0)
            root = Path(tmp)/'meta-latest'
            rows = list(records(root/'scores.jsonl'))
            self.assertEqual(len(rows),14)
            self.assertEqual(rows[0]['credit'],99)
            self.assertEqual(rows[1]['pair_baseline'],0)
            state = json.loads((root/'progress.json').read_text())
            self.assertEqual(state['rescored'],1)
            self.assertLessEqual(state['retrieval_pairs']['best'][1],
                                 state['retrieval_pairs']['best'][0])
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
        from tests import test_lexicon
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

    def test_useful_novelty(self):
        for reward, novel, bonus in [(0,True,0),(.25,True,.05),(.25,False,0),(1,True,.1)]:
            record = dict(reward=reward, novel_valid=novel)
            meta.assign_credit(record,.1)
            self.assertAlmostEqual(record['novelty_credit'],bonus)
            self.assertAlmostEqual(record['credit'],.5*max(0,reward-.1)+.4*reward+bonus)

    def test_portfolio(self):
        from meta_memory import request_from, Memory
        from sim_portfolio import diverse, tokens, select
        import random
        self.assertEqual(request_from('# sim: bm25 a p h2',True),['bm25','a p h2'])
        self.assertIsNone(request_from('# sim: bm25 keywords',True))
        def candidate(index, text):
            return dict(features=tokens(text), key=index, sequence=index, reward=.5, layout='X')
        a,b,c = candidate(1,'p a'),candidate(2,'p a'),candidate(3,'table td')
        self.assertEqual([item['key'] for item,_ in diverse([(a,1),(b,.9),(c,.8)])],[1,3])
        self.assertEqual(select([a,b,c],'X','table',random.Random(42),{})[0]['key'],3)
        memory = Memory(True)
        record = dict(pair_end=False, layout='X', parent_key='hash', parent_score=0)
        memory.observe(record)
        self.assertFalse(memory.evidence)
        memory.observe(dict(record,pair_end=True))
        self.assertEqual(memory.evidence[('X','hash')],(0,1))

    def test_memory_index_reuses_unchanged_completed_runs(self):
        from meta_memory import Memory
        with TemporaryDirectory() as root:
            root = Path(root)
            old = root/'old'
            old.mkdir()
            (old/'complete').write_text('1')
            (old/'initial.txt').write_text('Common elements: h1')
            (old/'scores.jsonl').write_text(json.dumps({
                'id': 1, 'layout': 'L', 'book': 1, 'reward': .5,
                'returned': 1, 'passed': True})+'\n')
            current = root/'current'
            current.mkdir()
            first = Memory()
            first.import_runs(root, current)
            self.assertTrue((current/'memory-index.json').is_file())
            second = Memory()
            second.import_runs(root, current)
            self.assertEqual(second.groups, first.groups)

    def test_fast_handoff_restores_progress_without_replaying_scores(self):
        with TemporaryDirectory() as root:
            from meta_trial import Study
            folder = Path(root)
            (folder/'progress.json').write_text(json.dumps({
                'attempts': 42, 'winners': {'1': {'id': 9, 'reward': .8}},
                'best': {'1': .8}, 'model_seconds': {}, 'pulls': {},
                'skipped': [], 'pairs': 2, 'test_wins': 1,
                'mean_test_delta': .1, 'modular': {}, 'fast_failures': 0}))
            messages = []
            study = Study(folder, dict(meta=True, fast_handoff=True,
                                       models=('small',), sources={'1': 'synthetic'}),
                          messages.append)
            self.assertEqual(study.turn, 42)
            self.assertEqual(study.winners[1]['id'], 9)
            self.assertTrue(any('compact progress summary' in m for m in messages))

    def test_handoff_request_is_applied_at_boundary(self):
        from meta_trial import apply_handoff_request, request_handoff
        from types import SimpleNamespace
        with TemporaryDirectory() as root:
            folder = Path(root)
            request_handoff(folder, 'small')
            study = SimpleNamespace(models=('large',), controllers={})
            config = {'models': ['large']}
            messages = []
            self.assertTrue(apply_handoff_request(study, folder, config, messages.append))
            self.assertEqual(study.models, ('small',))
            self.assertEqual(config['models'], ['small'])
            self.assertFalse((folder/'handoff-request.json').exists())
            self.assertTrue((folder/'handoff-applied.json').is_file())
