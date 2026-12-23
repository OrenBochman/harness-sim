import unittest

from harness import Context


class PolicyPluginTests(unittest.TestCase):
    def test_graceful_hopper_is_swappable_policy(self):
        ctx = Context()
        ctx.plugin('plugins:policy_plugin', {'models': ('fast',), 'seed': 1})
        policy = ctx.get('policy_plugin')
        self.assertEqual(policy.choose(['fast']), 'fast')
        policy.observe('fast', True, .1)
        self.assertEqual(policy.policy.tries['fast'], 1)
        self.assertEqual(policy.decision()['chosen'], 'fast')
        self.assertEqual(policy.decision()['policy'], 'graceful_hopper')
        ctx.close()
