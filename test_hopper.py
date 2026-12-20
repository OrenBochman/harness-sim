import unittest

from hopper import GracefulHopper


class TestGracefulHopper(unittest.TestCase):
    def test_success_per_second_beats_slow_model(self):
        h = GracefulHopper(['fast','slow'],seed=3)
        for _ in range(12):
            h.observe('fast',True,1)
            h.observe('slow',True,30)
        picks=[h.choose(['fast','slow']) for _ in range(20)]
        self.assertGreater(picks.count('fast'), picks.count('slow'))

    def test_prior_can_explore_unseen_model(self):
        h = GracefulHopper(['a','b'],seed=4)
        pick=h.choose(['a','b'],lambda m:{'probability':.9 if m=='b' else .1,'seconds':1})
        self.assertEqual(pick,'b')

