import unittest
import tempfile
from pathlib import Path

from harness import Context
from harness.events import RuntimeEvent, encode


class EventTests(unittest.TestCase):
    def test_typed_event_is_recorded_and_encoded(self):
        event = RuntimeEvent('test', {'value': 1})
        self.assertIn('"kind": "test"', encode(event))
        ctx = Context()
        ctx.plugin('plugins:event_plugin')
        sink = ctx.get('event_plugin')
        sink.emit('agent_call', role='planner')
        self.assertEqual(sink.recent()[0]['payload']['role'], 'planner')
        ctx.close()

    def test_events_flush_to_jsonl(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            ctx = Context()
            ctx.plugin('plugins:event_plugin', {'path': str(path)})
            ctx.get('event_plugin').emit('agent_result', tokens=3)
            ctx.close()
            self.assertIn('agent_result', path.read_text())
