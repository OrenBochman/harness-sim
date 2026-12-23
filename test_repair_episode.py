import unittest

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
