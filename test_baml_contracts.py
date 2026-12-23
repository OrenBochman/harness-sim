import tempfile
import unittest
from pathlib import Path

from baml_contracts import EditProposal, parse_edit_response
from harness_agent import edit_to_diff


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


if __name__ == "__main__":
    unittest.main()
