import unittest

from harness.circuit import CircuitBreaker


class CircuitBreakerTests(unittest.TestCase):
    def test_repeated_ast_blocks_and_returns_pivot_instruction(self):
        breaker = CircuitBreaker(repeat_limit=2)
        first = breaker.observe(5, 'ast-a', duplicate=False)
        second = breaker.observe(5, 'ast-a', duplicate=True)
        third = breaker.observe(5, 'ast-a', duplicate=True)
        self.assertFalse(first['blocked'])
        self.assertFalse(second['blocked'])
        self.assertTrue(third['blocked'])
        self.assertIn('State-change required', third['instruction'])

    def test_branches_have_independent_counters(self):
        breaker = CircuitBreaker(repeat_limit=1)
        self.assertFalse(breaker.observe(1, 'same')['blocked'])
        self.assertTrue(breaker.observe(1, 'same', duplicate=True)['blocked'])
        self.assertFalse(breaker.observe(2, 'same')['blocked'])
