import json
import tempfile
import unittest
from pathlib import Path

from harness import Context


class OrchestrationTests(unittest.TestCase):
    def test_event_and_atomic_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            ctx = Context()
            ctx.plugin('plugins:event_plugin')
            ctx.plugin('plugins:orchestration_plugin', {
                'folder': str(path), 'events': ctx.get('event_plugin')})
            coordinator = ctx.get('orchestration_plugin')
            coordinator.event('episode_start', source_attempt=3)
            state = coordinator.checkpoint(attempt=3, book=5, passed=False)
            self.assertEqual(state['book'], 5)
            self.assertFalse((path/'.episode-checkpoint.json').exists())
            saved = json.loads((path/'episode-checkpoint.json').read_text())
            self.assertEqual(saved['attempt'], 3)
            self.assertEqual(ctx.get('event_plugin').recent()[0]['kind'], 'episode_start')
            ctx.close()

