import unittest

from harness import Context
from harness.repair import RepairEpisode


class RepairEpisodeTests(unittest.TestCase):
    def test_test_first_promotion_path(self):
        episode = RepairEpisode('r1')
        for state in ('test', 'patch', 'validate', 'canary', 'promote'):
            episode.transition(state)
        self.assertEqual(episode.state, 'promote')
        self.assertEqual([event['state'] for event in episode.events],
                         ['test', 'patch', 'validate', 'canary', 'promote'])

    def test_failed_validation_can_roll_back_and_retry(self):
        episode = RepairEpisode('r2')
        episode.transition('test')
        episode.transition('patch')
        episode.transition('validate')
        episode.transition('rollback', reason='canary failed')
        episode.transition('diagnose')
        self.assertEqual(episode.state, 'diagnose')

    def test_safety_plugin_tracks_isolated_promotion(self):
        class Agent:
            def check(self, proposal): return True, 'tests passed'
            def promote(self, proposal): return '/tmp/patch'
            def rollback(self, patch_id): pass
        class Proposal:
            patch_id = 'p1'
        ctx = Context()
        ctx.plugin('plugins:repair_safety_plugin', {'agent': Agent()})
        plugin = ctx.get('repair_safety_plugin')
        self.assertEqual(plugin.promote('r3', Proposal()), '/tmp/patch')
        self.assertEqual(plugin.get('r3').state, 'promote')
        ctx.close()
