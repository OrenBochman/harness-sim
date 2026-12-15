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
