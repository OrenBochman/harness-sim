import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from bs4 import BeautifulSoup
import sim_trial as sim


class TestSim(unittest.TestCase):
    def test_reward(self):
        expected = [(0, 'head', 'a b c')]
        def score(rows, code='x', repeat=False):
            return sim.evaluate(rows, expected, 1, sim.words(expected), code, repeat)['reward']
        correct = [list(expected[0])]
        partial = [[0, 'head', 'a b']]
        self.assertGreater(score(correct), score(correct, 'longer program'))
        self.assertGreater(score(correct), score(correct * 2))
        self.assertGreater(score(partial), score(partial, repeat=True))
        self.assertGreater(score(partial), score([[0, 'head', 'x']]))
        self.assertEqual(score('timeout'), 0)
        self.assertEqual(sim.fingerprint('x=1'), sim.fingerprint('# note\nx = 1'))

    def test_transfer(self):
        page = BeautifulSoup('<body>Private</body>', 'html.parser').body
        with TemporaryDirectory() as root, patch.object(sim, 'generate') as ask, \
             patch.object(sim.trial, 'execute') as execute:
            ask.return_value = ('# suggestion\ndef extract(pages): return []', {})
            execute.return_value = [[0, 'Secret', 'Private']]
            out = Path(root)/'trial'
            sim.run([page], [(0, 'Secret', 'Private')], out, 4)
            self.assertEqual([c.args[0] for c in ask.call_args_list],
                             [m for m in sim.MODELS for _ in range(4)])
            self.assertIn('suggestion', ask.call_args_list[4].args[1])
            for c in ask.call_args_list:
                self.assertNotIn('Private', c.args[1])
                self.assertNotIn('Secret', c.args[1])
            self.assertEqual((out/'complete').read_text(), '8')
            self.assertTrue(json.loads((out/'scores.jsonl').read_text().splitlines()[4])['duplicate'])
