import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from bs4 import BeautifulSoup

import sim_trial as sim
from trial_control import blocks


class TestControl(unittest.TestCase):
    def test_cost(self):
        for load, expected in [(0, 3), (20, 8)]:
            history = []
            sizes = []
            for block in blocks(['a','b'], 12, 'adaptive', history):
                sizes.append(block.size)
                block.used = block.size
                for i in range(block.used):
                    switched = i == 0 and bool(history)
                    cost = load if switched else 0
                    history.append(dict(model=block.model, load_seconds=cost,
                                        switched=switched, seconds=cost+1))
            self.assertEqual(sizes[:4], [4,4,4,expected])
            self.assertEqual(len(history), 24)

    def simulate(self, **options):
        page = BeautifulSoup('<body>Example</body>', 'html.parser').body
        with TemporaryDirectory() as root, patch.object(sim, 'generate') as ask, \
             patch.object(sim.trial, 'execute', return_value=[[0,'X','Y']]):
            out = Path(root)/'trial'
            ask.side_effect = [(' ```python\n#',dict(done_reason='length',load_duration=1000000))]*6 + [
                ('def extract(pages): return []',dict(done_reason='stop'))]*36
            sim.run([page], [(0,'X','Y')], out, 21, models=sim.MODEL_SETS['qwen35'],
                    schedule='adaptive', **options)
            events = list(map(json.loads, (out/'sim.jsonl').read_text().splitlines()))
            self.assertEqual([e['stage'] for e in events], ['plan','parser','harness']*42)
            return list(map(json.loads,(out/'scores.jsonl').read_text().splitlines()))

    def test_feedback_and_yield(self):
        rows = self.simulate(adaptive=True)
        self.assertEqual(rows[3]['output_limit'], 816)
        self.assertEqual(rows[3]['memory'], 'one')
        self.assertEqual(rows[3]['policy'], 'compress')
        self.assertEqual(rows[3]['harness']['outcome']['reward_delta'], 0)
        self.assertTrue(rows[6]['switched'])
        self.assertEqual(rows[6]['load_seconds'], None)
        for model in sim.MODEL_SETS['qwen35']:
            self.assertEqual([r['attempt'] for r in rows if r['model']==model],list(range(1,22)))

    def test_controls(self):
        rows = self.simulate(adaptive=False)
        self.assertFalse(rows[6]['switched'])
        self.assertEqual(rows[8]['parent'], 7)
        self.assertTrue(all(r['output_limit']==560 for r in rows))
        rows = self.simulate(adaptive=True, limit=400, mode='none')
        self.assertTrue(all(r['output_limit']==400 and r['parent'] is None for r in rows))
