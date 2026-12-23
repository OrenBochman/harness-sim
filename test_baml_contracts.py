import tempfile
import unittest
from pathlib import Path

from baml_contracts import EditProposal, parse_edit_response
from harness_agent import edit_to_diff, update_to_diff


class BamlContractTest(unittest.TestCase):
    def test_exact_edit_contract(self):
        edit = parse_edit_response('{"file":"harness.py","old":"VALUE = 1","new":"VALUE = 2","reason":"fix"}')
        self.assertEqual(edit.file, "harness.py")

    def test_contract_rejects_prose_and_extra_fields(self):
        with self.assertRaises(ValueError):
            parse_edit_response("Here is the patch")
        with self.assertRaises(ValueError):
            parse_edit_response('{"file":"harness.py","old":"a","new":"b","reason":"x","extra":1}')

    def test_diff_is_created_deterministically(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "harness.py").write_text("VALUE = 1\n")
            diff = edit_to_diff(root, EditProposal("harness.py", "VALUE = 1", "VALUE = 2", "fix"))
            self.assertIn("--- a/harness.py", diff)
            self.assertIn("+++ b/harness.py", diff)
            self.assertIn("+VALUE = 2", diff)

    def test_typed_update_actions_target_the_right_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugins.py").write_text("class DemoPlugin:\n    pass\n")
            diff = update_to_diff(root, {
                "action": "update_plugin", "target": "plugins.py",
                "old": "class DemoPlugin:",
                "new": "class DemoPlugin:\n    \"\"\"updated\"\"\"",
                "reason": "add lifecycle note"})
            self.assertIn("+++ b/plugins.py", diff)
            with self.assertRaises(ValueError):
                update_to_diff(root, {"action": "update_config", "target": "plugins.py",
                                      "old": "class DemoPlugin:", "new": "x", "reason": "bad"})

    def test_add_plugin_can_create_a_new_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diff = update_to_diff(root, {
                "action": "add_plugin", "target": "harness/new_plugin.py",
                "old": "", "new": "def new_plugin(context, options):\n    return context\n",
                "reason": "add a lifecycle plugin"})
            self.assertIn("--- /dev/null", diff)
            self.assertIn("+++ b/harness/new_plugin.py", diff)


if __name__ == "__main__":
    unittest.main()
