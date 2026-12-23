import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from learning_ledgers import LearningLedger


class LearningLedgerTests(unittest.TestCase):
    def test_roles_have_separate_idempotent_streams(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            coder = LearningLedger(root / "coder.jsonl", "coder")
            harness = LearningLedger(root / "harness.jsonl", "harness")
            coder.append("attempt", event_id="attempt:1", status="promoted",
                         attempt_id=1, reward=.9, gain=.2, rollback="retained")
            coder.append("attempt", event_id="attempt:1", status="promoted",
                         attempt_id=1, reward=.9)
            harness.append("intervention", event_id="intervention:req:1",
                           status="promoted", request_id="req", patch_id="patch",
                           rollback="pending")
            self.assertEqual(len(coder.rows()), 1)
            self.assertEqual(coder.rows()[0]["role"], "coder")
            self.assertEqual(harness.rows()[0]["role"], "harness")
            self.assertEqual(json.loads((root / "coder.jsonl").read_text())["event"], "attempt")

    def test_role_and_required_fields_are_validated(self):
        with TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                LearningLedger(Path(temp) / "x", "mixed")
            ledger = LearningLedger(Path(temp) / "coder.jsonl", "coder")
            with self.assertRaises(ValueError):
                ledger.append("attempt", event_id="", status="rejected")
