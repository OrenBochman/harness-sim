import unittest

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
