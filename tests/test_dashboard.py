import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import dashboard


class TestAdaptiveDashboard(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        override = patch.object(dashboard, 'ROOT', root)
        override.start()
        self.addCleanup(override.stop)
        self.run = root/'study'
        self.run.mkdir()
        (root/'meta-latest').symlink_to('study')
        self.write('run.json', dict(meta=True, pid=os.getpid(), sources={'1':'private'}))
        learning = dict(attempts=1, incumbents={'1':dict(id=1), '2':dict(id=0)})
        self.write('progress.json', dict(learning=learning))
        self.scores = self.run/'scores.jsonl'
        self.scores.write_text(json.dumps(dict(id=1, helper='blocks', precision=.5))+'\n')
        self.write('baselines.jsonl', dict(book=2, precision=.4))
        self.write('transfers.jsonl', dict(source=1, book=2, passed=False))
        self.write('2.draws.json', [{'raw':'private'}, {'rejected':'duplicate AST'}, {}])
        self.record(2)
        (self.run/'hypotheses.md').write_text(
            'header\n```mermaid\nishikawa-beta\n  Example\n```\nfooter')

    def write(self, name, data):
        (self.run/name).write_text(json.dumps(data))

    def record(self, number):
        with self.scores.open('a') as out:
            print(json.dumps(dict(id=number, book=1, learning=True, mutation='diverse',
                                  helper='blocks', review={'coder':'check grouping'},
                                  edit_features={'private':1})), file=out)

    def test_archive_joins_old_incumbents_and_keeps_reviews(self):
        state = dashboard.snapshot()
        a = state['analytics']
        self.assertNotIn('private', json.dumps(a))
        self.assertNotIn('sources', state['meta'])
        self.assertEqual(a['chart'], 'ishikawa-beta\n  Example')
        self.assertEqual(a['best']['1']['precision'], .5)
        self.assertEqual(a['best']['2']['precision'], .4)
        self.assertEqual(a['history'][0]['pool'], 2)
        self.assertEqual(a['history'][0]['review']['coder'], 'check grouping')
        self.assertFalse(a['transfers'][0]['passed'])

    def test_new_scores_refresh_beyond_table_limit(self):
        dashboard.snapshot()
        for i in range(3, 504):
            self.record(i)
        state = dashboard.snapshot()
        self.assertEqual(len(state['rows']), 500)
        self.assertEqual(len(state['analytics']['history']), 502)
        self.assertIsNone(state['analytics']['history'][-1]['pool'])

    def test_symlinked_ledger_is_ignored(self):
        ledger = self.run/'hypotheses.md'
        ledger.rename(self.run/'target')
        ledger.symlink_to('target')
        self.assertEqual(dashboard.snapshot()['analytics']['chart'], '')

    def test_live_lock_across_process_namespaces(self):
        with (self.run.parent/'.meta.lock').open('w') as lock, \
                patch.object(dashboard.os, 'kill', side_effect=ProcessLookupError):
            self.assertEqual(dashboard.snapshot()['status'], 'Interrupted')
            dashboard.fcntl.flock(lock, dashboard.fcntl.LOCK_EX)
            self.assertEqual(dashboard.snapshot()['status'], 'Running')

    def test_typed_runtime_events_are_exposed_with_provenance(self):
        events = self.run/'runtime-events.jsonl'
        events.write_text(json.dumps({
            'kind': 'agent_result',
            'timestamp': '2026-01-01T00:00:00Z',
            'payload': {'role': 'coder', 'tokens': 12, 'input_tokens': 7,
                        'source_attempt': 4},
        })+'\n')
        state = dashboard.snapshot()
        self.assertEqual(len(state['runtimeEvents']), 1)
        event = state['runtimeEvents'][0]
        self.assertEqual(event['producer'], 'coder')
        self.assertEqual(event['numerator'], 12)
        self.assertEqual(event['denominator'], 7)
        self.assertEqual(event['source'], 4)

    def test_harness_interventions_expose_measurement_fields(self):
        (self.run/'harness-learning.jsonl').write_text(json.dumps({
            'role': 'harness', 'event': 'intervention', 'event_id': 'i:1',
            'status': 'promoted', 'cost': 1.2, 'parser_gain': .04,
            'diagnostic_gain': .2, 'regression_risk': .1,
            'rollback': 'pending', 'before_cohort': {'n': 3},
            'after_cohort': {'n': 2},
        })+'\n')
        item = dashboard.snapshot()['interventions'][0]
        self.assertEqual(item['status'], 'promoted')
        self.assertEqual(item['before_cohort']['n'], 3)
        self.assertEqual(item['parser_gain'], .04)

    def test_prompt_revision_outcomes_are_exposed(self):
        (self.run/'harness-learning.jsonl').write_text(
            json.dumps({'role': 'harness', 'event': 'intervention',
                        'event_id': 'prompt:1', 'status': 'promoted',
                        'prompt_role': 'coder', 'prompt_version': 'ab12cd34',
                        'fixer_prompt_version': 'ef56gh78'})+'\n'+
            json.dumps({'role': 'harness', 'event': 'intervention_followup',
                        'event_id': 'followup:1', 'intervention_id': 'prompt:1',
                        'prompt_sample_n': 4, 'prompt_passed': 3,
                        'prompt_missed': 1, 'prompt_pass_rate': .75,
                        'prompt_mean_reward': .8, 'issue_status': 'recurring',
                        'disposition': 'follow_up_required'})+'\n')
        item = dashboard.snapshot()['interventions'][0]
        self.assertEqual(item['prompt_role'], 'coder')
        self.assertEqual(item['prompt_version'], 'ab12cd34')
        self.assertEqual(item['prompt_sample_n'], 4)
        self.assertEqual(item['prompt_missed'], 1)
        self.assertEqual(item['disposition'], 'follow_up_required')

    def test_intervention_followup_closes_measurement(self):
        (self.run/'harness-learning.jsonl').write_text(
            json.dumps({'role': 'harness', 'event': 'intervention',
                        'event_id': 'i:2', 'status': 'promoted',
                        'before_cohort': {'n': 3}})+'\n'+
            json.dumps({'role': 'harness', 'event': 'intervention_followup',
                        'event_id': 'f:2', 'intervention_id': 'i:2',
                        'after_cohort': {'n': 4}, 'parser_gain': .08,
                        'rollback': 'retained'})+'\n')
        item = dashboard.snapshot()['interventions'][0]
        self.assertEqual(item['after_cohort']['n'], 4)
        self.assertEqual(item['status'], 'promoted')
        self.assertEqual(item['rollback'], 'retained')
