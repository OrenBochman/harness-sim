import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import release_gate


class ReleaseGateTests(unittest.TestCase):
    def write_complete_run(self, root):
        run = root / "smoke"
        run.mkdir(parents=True)
        (run / "run.json").write_text(json.dumps({"meta": True, "total": 1}))
        (run / "scores.jsonl").write_text(json.dumps({"id": 1, "book": 99}) + "\n")
        (run / "complete").write_text("1")
        (root / "latest").symlink_to("smoke")

    def test_completed_dashboard_passes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.write_complete_run(root)
            self.assertIsNone(release_gate.dashboard_failure(root))

    def test_interrupted_dashboard_blocks(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            run = root / "smoke"
            run.mkdir()
            (run / "run.json").write_text(json.dumps({"meta": True, "pid": 999999}))
            (run / "scores.jsonl").write_text("")
            (root / "latest").symlink_to("smoke")
            self.assertIn("stale or incomplete", release_gate.dashboard_failure(root))

    def test_failed_check_is_a_gate_failure(self):
        with TemporaryDirectory() as temp:
            with self.assertRaises(release_gate.GateFailure):
                release_gate.run_check(("false",), label="smoke", cwd=temp,
                                       env=None, timeout=5)


if __name__ == "__main__":
    unittest.main()
