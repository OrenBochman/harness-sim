import unittest

from harness import Context
from harness.policy import PolicyState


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

    def test_sticky_hopper_is_configurable(self):
        from plugins import PolicyPlugin
        policy = PolicyPlugin(None, {'policy': 'sticky_hopper', 'models': ['a', 'b'],
                                     'half_life': 4})
        self.assertEqual(policy.policy.posterior.decay, 2 ** (-1 / 4))

    def test_shared_state_action_outcome_interface_is_replayable(self):
        ctx = Context()
        ctx.plugin('plugins:policy_plugin', {'models': ('fast', 'slow'), 'seed': 2})
        policy = ctx.get('policy_plugin')
        action = policy.act(PolicyState(('fast', 'slow'), current='fast', parent=7,
                                        context={'stage': 'plan'}))
        self.assertIn(action['action'], ('fast', 'slow'))
        self.assertEqual(action['state']['parent'], 7)
        policy.observe(action['action'], True, .2, switched=False)
        decision = policy.decision()
        self.assertEqual(decision['policy_version'], '1')
        self.assertTrue(decision['outcome']['success'])
        self.assertEqual(decision['outcome']['action'], action['action'])
        ctx.close()
        ctx.close()
