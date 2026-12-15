import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hello


class TestLoop(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'lesson.json'

    def test_demo(self):
        hello.train('demo', self.path)
        self.assertEqual(hello.check('demo', self.path), (0, 2))

    def test_no_change_on_tie_or_regression(self):
        for replies in (['Hello, world!'] * 2, ['Hello, world!', 'Wrong']):
            with patch('hello.ask', side_effect=replies) as ask:
                self.assertFalse(hello.train('ollama', self.path)['accepted'])
                self.assertIsNone(hello.check('codex', self.path))
                self.assertEqual(ask.call_count, 2)

    def test_transfer_can_hurt(self):
        hello.train('demo', self.path)
        original = self.path.read_bytes()
        with patch('hello.ask', side_effect=['5', 'Five', 'CAT', 'cat']) as ask:
            self.assertEqual(hello.check('codex', self.path), (2, 0))
            self.assertTrue(all(c.args[0] == 'codex' for c in ask.call_args_list))
        self.assertEqual(self.path.read_bytes(), original)


class TestMetrics(unittest.TestCase):
    def test_ollama_units_and_throughput(self):
        stats = hello.ollama_metrics(dict(
            model='local', prompt_eval_count=21, eval_count=5,
            total_duration=4_000_000_000, load_duration=3_000_000_000,
            prompt_eval_duration=500_000, eval_duration=250_000_000))
        self.assertEqual(stats['input_tokens'], 21)
        self.assertEqual(stats['output_tokens'], 5)
        self.assertEqual(stats['total_ms'], 4000)
        self.assertEqual(stats['load_ms'], 3000)
        self.assertEqual(stats['prompt_eval_ms'], .5)
        self.assertEqual(stats['eval_ms'], 250)
        self.assertEqual(stats['tokens_per_second'], 20)

    def test_unknown_and_zero(self):
        stats = hello.ollama_metrics(dict(model='m', eval_duration=0, eval_count=0))
        self.assertIsNone(stats['input_tokens'])
        self.assertEqual(stats['output_tokens'], 0)
        self.assertNotIn('tokens_per_second', stats)

    def test_codex_usage(self):
        event = json.dumps(dict(type='turn.completed', usage=dict(
            input_tokens=20, cached_input_tokens=12, output_tokens=4)))
        stats = hello.codex_metrics('\n'.join(['{"type":"thread.started"}', event, event]))
        self.assertEqual(stats, dict(input_tokens=40, cached_input_tokens=24, output_tokens=8))

    def test_warmup_and_greeting_logged_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'metrics.jsonl'
            with patch.object(hello, 'METRICS', log), patch.object(
                    hello, 'generate', side_effect=[('OK', {}), ('Hello, world!', {})]):
                hello.ask('ollama', 'Reply with OK.', False, warmup=True)
                hello.ask('ollama', hello.TRAIN[0][0], True)
            warm, scored = map(json.loads, log.read_text().splitlines())
            self.assertIsNone(warm['passed'])
            self.assertEqual(warm['variant'], 'warmup')
            self.assertTrue(scored['passed'])
            self.assertEqual(scored['variant'], 'edited')
            self.assertGreaterEqual(scored['wall_ms'], 0)
