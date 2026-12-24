import tempfile
import unittest
from pathlib import Path

from harness.config import load
from harness.roles import ROLE_POLICIES, configure


class RuntimeConfigTests(unittest.TestCase):
    def test_yaml_loads_policy_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'runtime.yaml'
            path.write_text('roles:\n  planner: {limit: 77, temperature: 0.1}\n')
            value = load(path)
        self.assertEqual(value['roles']['planner']['limit'], 77)

    def test_role_override_is_scalar_and_reversible(self):
        original = ROLE_POLICIES['planner']
        try:
            configure({'planner': {'limit': 77, 'temperature': .1}})
            self.assertEqual(ROLE_POLICIES['planner'].limit, 77)
        finally:
            ROLE_POLICIES['planner'] = original

    def test_validation_rejects_unsafe_retry_values(self):
        with self.assertRaises(ValueError):
            load_value = {'recovery': {'contract_retries': 99}}
            from harness.config import validate
            validate(load_value)
