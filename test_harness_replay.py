import json
import tempfile
import unittest
from pathlib import Path

from harness_replay import extract, replay


class HarnessReplayTest(unittest.TestCase):
    def test_extract_and_replay_synthetic_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scores = root / "scores.jsonl"
            rows = [
                {"id": 1, "harness_requests": [{"text": "please add a structural probe"}]},
                {"id": 2, "review": {"harness": "Please add a structural probe"}},
            ]
            scores.write_text("\n".join(json.dumps(row) for row in rows))
            requests = root / "requests.jsonl"
            self.assertEqual(extract(scores, requests), 1)
            repo = root / "repo"
            repo.mkdir()
            (repo / "harness.py").write_text("VALUE = 1\n")
            patch = """diff --git a/harness.py b/harness.py
--- a/harness.py
+++ b/harness.py
@@ -1 +1 @@
-VALUE = 1
+VALUE = 2
"""
            results = root / "results.jsonl"
            replay(requests, repo, results, generator=lambda request: patch,
                   test_command=("python", "-c", "import harness"))
            row = json.loads(results.read_text())
            self.assertEqual(row["status"], "patch_passed")
            self.assertEqual((repo / "harness.py").read_text(), "VALUE = 1\n")


if __name__ == "__main__":
    unittest.main()
