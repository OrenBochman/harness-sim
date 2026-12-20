import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import sim_trial as sim
from parser_preflight import fix_joins, apply_runtime


BAD = """def extract(pages):
    word = 'α' + ' '.join(t.get_text().split() for t in pages)
    return [(0, word, 'definition')]
"""


class TestPreflight(unittest.TestCase):
    def test_focused_fix(self):
        fixed, lines = fix_joins(BAD)
        self.assertEqual(lines, [2])
        self.assertIn("'α' + ' '.join(' '.join(t.get_text().split()) for t in pages)", fixed)
        for code in (fixed, 'x = " ".join(tag.get_text().split())', 'bad(',
                     'x = obj.join(t.get_text().split() for t in tags)'):
            self.assertEqual(fix_joins(code), (code, []))

    def test_normalized_runtime(self):
        history = [dict(model='slow', work_seconds=20), dict(model='fast', work_seconds=2)]
        def cost(model, seconds):
            r = dict(model=model, seconds=seconds+4, load_seconds=4, reward=.96)
            apply_runtime(r, history)
            self.assertGreater(r['reward'], .95)
            return r['runtime_penalty']
        self.assertEqual(cost('slow',20), cost('fast',2))
        self.assertLess(cost('slow',10), cost('slow',40))

    def test_preserve_winner(self):
        page = BeautifulSoup('<body>Example</body>', 'html.parser').body
        with TemporaryDirectory() as root, patch.object(sim, 'generate') as ask, \
             patch.object(sim.trial, 'execute') as execute:
            out = Path(root)/'run'
            ask.side_effect = [(BAD, {}), ('def extract(pages): return []', {}),
                               ('def extract(pages): return []', {})]
            execute.side_effect = [[[0,'A','B']], [], []]
            sim.run([page], [(0,'A','B')], out, 3, models=sim.MODELS[1:],
                    mode='one', adaptive=True)
            self.assertEqual((out/'1.original.txt').read_text(), BAD.strip())
            self.assertEqual((out/'winner.txt').read_text(), fix_joins(BAD.strip())[0])
            self.assertIn('Candidate #1', (out/'3.prompt.txt').read_text())
            records = list(map(json.loads, (out/'scores.jsonl').read_text().splitlines()))
            self.assertEqual(records[0]['preflight_lines'], [2])
            self.assertEqual(records[2]['policy'], 'optimize')
            self.assertEqual(records[2]['parent'], 1)
