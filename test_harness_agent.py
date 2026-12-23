import json
import tempfile
import unittest
from urllib.error import HTTPError
from pathlib import Path

from harness_agent import (HarnessImprovementLoop, HarnessPatchAgent, PatchProposal,
                           collect_coder_reviews, collect_requests)
from harness_agent import HARNESS_MODELS


class HarnessAgentTest(unittest.TestCase):
    def test_small_coder_is_in_adaptive_pool(self):
        self.assertIn("qwen2.5-coder:1.5b", HARNESS_MODELS)
        self.assertIn("codegemma:2b", HARNESS_MODELS)

    def test_repeated_requests_are_aggregated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.jsonl"
            rows = [
                {"id": 1, "book": 2, "model": "toy", "harness_requests": [{"text": "please add a structural probe"}]},
                {"id": 2, "book": 2, "model": "toy", "harness": {"request": "Please add a structural probe"},
                 "review": {"complaint": "coder-only complaint"}},
            ]
            path.write_text("\n".join(json.dumps(row) for row in rows))
            found = collect_requests(path)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].count, 2)

    def test_coder_review_is_separate_from_harness_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.jsonl"
            path.write_text(json.dumps({"id": 1, "review": {
                "complaint": "The CSS selector is too narrow; broaden the parser selector."
            }}))
            self.assertEqual(collect_requests(path), [])
            reviews = collect_coder_reviews(path)
            self.assertEqual(reviews[0].kind, "coder_review")

    def test_harness_report_is_not_a_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.jsonl"
            path.write_text(json.dumps({"id": 1, "review": {
                "harness": "Book 7. Hypothesis: definition boundary. Exact 8506/8695"
            }}))
            self.assertEqual(collect_requests(path), [])

    def test_actionable_harness_review_is_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.jsonl"
            path.write_text(json.dumps({"id": 1, "review": {
                "harness": "The harness should add a retry for truncated output."
            }}))
            found = collect_requests(path)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].kind, "harness_request")

    def test_patch_is_reversible_and_scope_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            (repo / "harness.py").write_text("VALUE = 1\n")
            agent = HarnessPatchAgent(repo, test_command=("python", "-c", "import harness"))
            patch = """diff --git a/harness.py b/harness.py
index 9c4f4f1..f4d9d1c 100644
--- a/harness.py
+++ b/harness.py
@@ -1 +1 @@
-VALUE = 1
+VALUE = 2
"""
            proposal = PatchProposal("request-1", patch)
            saved = agent.promote(proposal)
            self.assertEqual((repo / "harness.py").read_text(), "VALUE = 2\n")
            agent.rollback(proposal.patch_id)
            self.assertEqual((repo / "harness.py").read_text(), "VALUE = 1\n")
            self.assertTrue(saved.is_file())

    def test_private_data_patch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            agent = HarnessPatchAgent(repo)
            with self.assertRaises(ValueError):
                agent.validate_scope("--- a/data/x.py\n+++ b/data/x.py\n@@\n")

    def test_checkpoint_loop_promotes_and_requests_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "harness.py").write_text("VALUE = 1\n")
            scores = root / "scores.jsonl"
            scores.write_text(json.dumps({"id": 1, "book": 1, "harness_requests": [{"text": "change value"}]}) + "\n" +
                              json.dumps({"id": 2, "book": 1, "harness_requests": [{"text": "change value"}]}) + "\n")
            loop = HarnessImprovementLoop(root, model="toy", threshold=2)
            loop.agent.test_command = ("python", "-c", "import harness")
            loop._generate = lambda request, model=None, reason="": """diff --git a/harness.py b/harness.py
--- a/harness.py
+++ b/harness.py
@@ -1 +1 @@
-VALUE = 1
+VALUE = 2
"""
            result = loop.run(scores, checkpoint=True)
            self.assertEqual(result["status"], "promoted")
            self.assertTrue(result["restart_required"])
            self.assertEqual((root / "harness.py").read_text(), "VALUE = 2\n")

    def test_failed_repair_emits_harness_retry_for_next_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "harness.py").write_text("VALUE = 1\n")
            scores = root / "scores.jsonl"
            scores.write_text(json.dumps({"id": 1, "harness_requests": [{"text": "please add a structural probe"}]}) + "\n" +
                              json.dumps({"id": 2, "harness_requests": [{"text": "please add a structural probe"}]}) + "\n")
            sim = root / "sim.jsonl"
            loop = HarnessImprovementLoop(root, model="toy", threshold=2)
            loop._generate = lambda request, model=None, reason="": "not a diff"
            first = loop.run(scores, checkpoint=True, block=4, sim_path=sim)
            self.assertEqual(first["status"], "retry_scheduled")
            self.assertEqual(json.loads(sim.read_text())["kind"], "harness_to_harness_retry")
            self.assertEqual(loop.run(scores, checkpoint=True, block=4, sim_path=sim)["status"], "no_action")
            self.assertEqual(loop.retry_after[json.loads(sim.read_text())["request_id"]], 5)

    def test_harness_model_error_is_retryable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "harness.py").write_text("VALUE = 1\n")
            scores = root / "scores.jsonl"
            scores.write_text(json.dumps({"id": 1, "harness_requests": [{"text": "please add a structural probe"}]}) + "\n" +
                              json.dumps({"id": 2, "harness_requests": [{"text": "please add a structural probe"}]}) + "\n")
            sim = root / "sim.jsonl"
            loop = HarnessImprovementLoop(root, model="toy", threshold=2)
            loop._generate = lambda *args: (_ for _ in ()).throw(HTTPError("http://localhost", 400, "bad request", {}, None))
            result = loop.run(scores, checkpoint=True, block=2, sim_path=sim)
            self.assertEqual(result["status"], "retry_scheduled")
            self.assertIn("HTTPError 400", json.loads(sim.read_text())["reason"])


if __name__ == "__main__":
    unittest.main()
