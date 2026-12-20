import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import parser_trial as trial


class TestTrial(unittest.TestCase):
    def test_anonymous(self):
        body = BeautifulSoup('<body><p class="hidden"><a href="private">Secret</a>'
                             '</p><bookname>Other</bookname></body>', 'html.parser').body
        summary = trial.diagnostics([body, body])
        for secret in ('hidden', 'private', 'Secret', 'bookname', 'Other'):
            self.assertNotIn(secret, summary)
        self.assertIn('p.c0 -> p.c0: 1', summary)

    def test_exact_order_and_duplicates(self):
        target = [(2,'A','D'), (3,'B','E')]
        correct = [list(t) for t in target]
        self.assertTrue(trial.score(correct, target, 4)['passed'])
        for rows in (correct[::-1], [correct[0]]*2, [[2,'A','partial']], [], [[1]]):
            self.assertFalse(trial.score(rows, target, 4)['passed'])
        self.assertEqual(trial.score([correct[0]]*2, target, 4)['exact_entries'], 1)

    def test_closed_loop(self):
        body = BeautifulSoup('<body><p>Private sample</p></body>', 'html.parser').body
        with tempfile.TemporaryDirectory() as root, patch.object(trial, 'request') as ask, \
             patch.object(trial, 'execute') as execute:
            ask.return_value = ('def extract(pages): return []', {})
            execute.side_effect = [[], [[0, 'Secret', 'Private sample']]]
            out = Path(root) / 'results'
            trial.run([body], [(0,'Secret','Private sample')], out)
            self.assertEqual(ask.call_count, 2)
            prompt = ask.call_args.args[0]
            self.assertNotIn('Private sample', prompt)
            self.assertNotIn('Secret', prompt)
            self.assertIn('"returned": 0', prompt)
            self.assertIn('def extract(pages)', prompt)
            results = list(map(json.loads, (out/'scores.jsonl').read_text().splitlines()))
            self.assertEqual([r['passed'] for r in results], [False, True])

    def test_bandit(self):
        target = [(0, 'Secret', 'Private')]
        right = [list(target[0])]
        partial = [[0, 'Secret', 'short']]
        self.assertAlmostEqual(trial.reward(trial.score(partial, target, 1)), 0.4)
        self.assertLess(trial.reward(trial.score(right*2, target, 1)), 1)
        self.assertEqual(trial.reward(trial.score('timeout', target, 1)), 0)
        body = BeautifulSoup('<body>Private</body>', 'html.parser').body
        with tempfile.TemporaryDirectory() as root, patch.object(trial, 'request') as ask, \
             patch.object(trial, 'execute') as execute:
            ask.side_effect = [(f'# idea {i}\ndef extract(pages): return []', {}) for i in range(5)]
            execute.side_effect = [[], partial, [], [], right]
            out = Path(root) / 'results'
            trial.run([body], target, out, bandit=True)
            results = list(map(json.loads, (out/'scores.jsonl').read_text().splitlines()))
            self.assertEqual([r['arm'] for r in results], [1,2,3,4,2])
            self.assertEqual(results[-1]['parent'], 2)
            self.assertTrue(results[-1]['duplicate'])
            self.assertEqual(results[-1]['reward'], 1)
            self.assertEqual(len({r['seed'] for r in results}), 5)
            self.assertIn('# idea 0', ask.call_args_list[1].args[0])
            self.assertIn('"returned": 1', ask.call_args.args[0])
            for call in ask.call_args_list:
                self.assertNotIn('Secret', call.args[0])
                self.assertNotIn('Private', call.args[0])
