import unittest

from harness.roles import policy_for


class RolePolicyTests(unittest.TestCase):
    def test_structured_roles_have_safe_defaults(self):
        planner = policy_for("planner")
        self.assertTrue(planner.structured)
        self.assertTrue(planner.thinking)
        self.assertLess(planner.limit, 512)
        self.assertIn("fishbone", planner.tools)

    def test_coder_is_free_form_and_overrideable(self):
        coder = policy_for("coder")
        self.assertFalse(coder.structured)
        self.assertNotIn("fishbone", coder.tools)
        custom = policy_for("coder", limit=42, temperature=.7)
        self.assertEqual((custom.limit, custom.temperature), (42, .7))
