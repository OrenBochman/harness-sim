import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hello
from reward import decision, reward, summarize


def row(tokens=100, ms=1000, passed=True):
    return dict(tokens=tokens, wall_ms=ms, passed=passed)


class RewardTests(unittest.TestCase):
    def test_bounds_and_monotonicity(self):
        self.assertEqual(reward(False, 0, 0), 0)
        self.assertAlmostEqual(reward(True, 0, 0), 1)
        self.assertAlmostEqual(reward(True, 100, 1000), .9)
        self.assertLess(reward(True, 101, 1000), .9)
        self.assertLess(reward(True, 100, 1001), .9)

    def test_accuracy_overrides_cost(self):
        slow = [row(100000, 100000)] * 10
        fast = [row(1, 1)] * 9 + [row(passed=False)]
        result = summarize([slow, fast])
        self.assertGreater(result['edited']['reward'], result['plain']['reward'])
        self.assertFalse(decision(result))
        self.assertTrue(decision(summarize([fast, slow])))

    def test_equal_accuracy(self):
        for better in (row(tokens=5), row(ms=10)):
            self.assertTrue(decision(summarize([[row()], [better]])))
        for other in (row(ms=999), row(), row(tokens=200)):
            self.assertFalse(decision(summarize([[row()], [other]])))
        self.assertFalse(decision(summarize([[row(passed=False)], [row(0, 0, False)]])))

    def test_missing_usage_disables_cost_for_both(self):
        result = summarize([[row(tokens=None)], [row(1, 1)]])
        self.assertFalse(result['measured'])
        self.assertEqual(result['edited']['reward'], 1)
        self.assertFalse(decision(result))

    def test_three_trials_and_handoff(self):
        order = []

        def fake_ask(provider, task, edited, *, record, trial):
            order.append((trial, edited))
            record.update(row(tokens=10 if edited else 500))
            return dict(hello.TRAIN + hello.TEST)[task]

        with tempfile.TemporaryDirectory() as tmp, patch('hello.ask', fake_ask):
            path = Path(tmp) / 'lesson.json'
            lesson = hello.train('ollama', path, trials=3)
            self.assertEqual(order, [(1, False), (1, True), (2, True), (2, False),
                                     (3, False), (3, True)])
            self.assertTrue(lesson['accepted'])
            self.assertEqual(hello.check('codex', path, trials=3), (6, 6))
            lesson['accepted'] = False
            path.write_text(json.dumps(lesson))
            with self.assertRaises(ValueError):
                hello.check('codex', path)

    def test_previous_lessons_still_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'lesson.json'
            path.write_text(json.dumps(dict(schema='hello/1', source='ollama',
                                            candidate='answer-only', plain=0,
                                            edited=1, accepted=True)))
            self.assertEqual(hello.check('demo', path), (0, 2))

    def test_invalid_or_unpaired_results(self):
        with self.assertRaises(ValueError):
            summarize([[row()]])
        result = summarize([[row()], [row()]])
        result['edited']['reward'] = float('nan')
        with self.assertRaises(ValueError):
            decision(result)


class TestWarmup(unittest.TestCase):
    def test_only_warmup_is_capped(self):
        with patch.dict('os.environ', OLLAMA_MODEL='local'), patch('hello.urlopen') as api:
            for warmup in (True, False):
                api.return_value.__enter__.return_value.read.return_value = (
                    b'{"model":"local","response":"OK"}')
                hello.generate('ollama', 'example', 'example', False, warmup=warmup)
                options = json.loads(api.call_args.args[0].data)['options']
                self.assertEqual(options.get('num_predict'), 32 if warmup else None)
