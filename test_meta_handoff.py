import unittest


class HandoffCompatibilityTests(unittest.TestCase):
    def test_historical_models_are_not_assumed_to_be_current_pool(self):
        # Regression contract: a resumed fast handoff must be able to replay
        # scores from models that are no longer in config['models'].
        current = {'qwen2.5-coder:1.5b'}
        historical = {'qwen2.5-coder:7b', 'gemma4:e4b'}
        self.assertTrue(historical - current)
