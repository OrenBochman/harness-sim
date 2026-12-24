import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

import dashboard
import experiment
import sim_trial as sim


class TestExperiment(unittest.TestCase):
    def test_monitor_reuses_existing_port(self):
        with patch.object(experiment.dashboard, 'listen', side_effect=OSError), \
             patch('builtins.print') as output:
            with experiment.monitor(8765, False):
                pass
        output.assert_called_once()
        self.assertIn('using the existing monitor', output.call_args.args[0])

    def test_single_message(self):
        experience = dict(idea='idea', returned=1, precision=1, recall=1, definition_f1=1,
                          exact_entries=1, duplicate=False, code='#'+'x'*2000+'\ndef extract(pages): return []')
        history = [dict(experience, id=1, reward=1), dict(experience, id=2, reward=0)]
        text = sim.one_message(history, 'refine')
        self.assertIn('def extract', text)
        self.assertNotIn('#2', text)
        self.assertNotIn('xxx', text)
        self.assertIn('#2', sim.one_message(history, 'repair'))
        self.assertNotIn('idea', sim.prompt('', history, sim.POLICIES[0], 'none'))

    def test_local_run(self):
        page = BeautifulSoup('<body>Private</body>', 'html.parser').body
        args = ['experiment', 'run', '--book', '1', '--attempts', '2', '--no-web']
        mask = os.umask(0o077)
        self.addCleanup(os.umask, mask)
        with TemporaryDirectory() as root, patch.object(dashboard, 'ROOT', Path(root)), \
             patch('sys.argv', args), patch.object(sim.trial, 'load_trial') as load, \
             patch.object(sim, 'generate') as ask, patch.object(sim.trial, 'execute', return_value=[]):
            load.return_value = ([page], [(0, 'Secret', 'Private')])
            ask.return_value = ('def extract(pages): return []', dict(done_reason='stop'))
            self.assertEqual(experiment.main(), 0)
            self.assertEqual([c.args[-1] for c in ask.call_args_list], [560,1024,560,1024])
            state = dashboard.snapshot('../../etc', '3')
            self.assertEqual(state['status'], 'Complete')
            self.assertEqual(len(state['rows']), 4)
            self.assertIn('Candidate #1', state['notes'])
            self.assertNotIn('Private', json.dumps(state))
            self.assertIn('Complete', (Path(root)/'latest/run.log').read_text())
            self.assertEqual(experiment.main(), 0)
            self.assertEqual(len(dashboard.snapshot()['runs']), 2)

    def test_truncation(self):
        page = BeautifulSoup('<body>P</body>', 'html.parser').body
        with TemporaryDirectory() as root, patch.object(sim, 'generate') as ask, \
             patch.object(sim.trial, 'execute') as execute:
            ask.return_value = ('```python\ndef extract(pages):', dict(done_reason='length'))
            out = Path(root)/'run'
            sim.run([page], [(0,'A','B')], out, 1, models=sim.MODELS[1:], mode='one')
            execute.assert_not_called()
            self.assertEqual(json.loads((out/'scores.jsonl').read_text())['error'], 'truncated output')
