import unittest

from hopper import DiscountedBeta, GracefulHopper, StickyHopper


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


class TestDiscountedThompson(unittest.TestCase):
    def test_recent_failure_overrides_old_success(self):
        posterior = DiscountedBeta(decay=0.5, seed=2)
        for _ in range(20):
            posterior.observe('model', True)
        for _ in range(8):
            posterior.observe('other', False)
        posterior.observe('model', False)
        self.assertLess(posterior.mean('model'), 0.75)

    def test_state_round_trip(self):
        posterior = DiscountedBeta(decay=0.9, seed=1)
        posterior.observe('a', True)
        restored = DiscountedBeta(decay=0.9, seed=1)
        restored.load_state(posterior.state())
        self.assertEqual(restored.state()['clock'], posterior.state()['clock'])
        self.assertAlmostEqual(restored.mean('a'), posterior.mean('a'))

    def test_half_life_is_configurable(self):
        short = DiscountedBeta(half_life=2, seed=1)
        long = DiscountedBeta(half_life=20, seed=1)
        for _ in range(10):
            short.observe('a', True)
            long.observe('a', True)
            short.observe('b', False)
            long.observe('b', False)
        short.observe('a', False)
        long.observe('a', False)
        self.assertLess(short.mean('a'), long.mean('a'))


class TestStickyHopper(unittest.TestCase):
    def test_minimum_dwell_prevents_thrashing(self):
        hopper = StickyHopper(['a', 'b'], seed=4, min_dwell=3)
        first = hopper.choose(['a', 'b'])
        for _ in range(2):
            self.assertEqual(hopper.choose(['a', 'b'], current=first), first)
            hopper.observe(first, False, 1)
        self.assertEqual(hopper.dwell, 2)
        hopper.observe(first, False, 1)
        self.assertEqual(hopper.dwell, 3)

    def test_switch_cost_and_margin_keep_incumbent(self):
        hopper = StickyHopper(['a', 'b'], seed=7, min_dwell=0,
                              switch_margin=.2, switch_cost=1000)
        hopper.current = 'a'
        hopper.dwell = 5
        self.assertEqual(hopper.choose(['a', 'b'], current='a'), 'a')

    def test_sticky_hopper_prefers_recent_fast_wins(self):
        hopper = StickyHopper(['fast', 'slow'], seed=3, min_dwell=0,
                              switch_margin=0, switch_cost=0)
        for _ in range(12):
            hopper.observe('fast', True, 1)
            hopper.observe('slow', True, 30)
        picks = [hopper.choose(['fast', 'slow'], current='fast') for _ in range(20)]
        self.assertGreater(picks.count('fast'), picks.count('slow'))

    def test_sticky_state_round_trip(self):
        hopper = StickyHopper(['a', 'b'], seed=8)
        hopper.choose(['a', 'b'])
        hopper.observe(hopper.current, True, 1)
        restored = StickyHopper(['a', 'b'], seed=8)
        restored.load_state(hopper.state())
        self.assertEqual(restored.current, hopper.current)
        self.assertEqual(restored.dwell, hopper.dwell)

