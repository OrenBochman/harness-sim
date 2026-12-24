import json
import tempfile
import unittest
from urllib.error import HTTPError
from pathlib import Path

from harness_agent import (HarnessImprovementLoop, HarnessPatchAgent, PatchProposal,
                           collect_coder_reviews, collect_requests, update_to_diff)
from harness.prompts import apply_role_prompt, revision_id
from harness_agent import HARNESS_MODELS


class HarnessAgentTest(unittest.TestCase):
    def test_prompt_update_is_versioned_reversible_and_applies_at_call_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            config = repo / "harness.prompts.json"
            config.write_text('{"schema_version": 1, "roles": {}}\n', encoding="utf-8")
            update = {
                "action": "update_prompt", "target": "coder", "old": "",
                "new": "Preserve established behavior and state a focused hypothesis.",
                "reason": "The coder repeats broad edits without checking prior behavior.",
                "use_case": "Repeated broad parser changes",
                "activation_point": "next coder call",
                "expected_effect": "Focused edits retain correct behavior",
                "replay_check": "Replay the original synthetic failure",
            }
            patch = update_to_diff(repo, update)
            proposal = PatchProposal("prompt-request", patch)
            agent = HarnessPatchAgent(repo, test_command=("python", "-c", "pass"))
            agent.promote(proposal)

            effective, metadata = apply_role_prompt("coder", "Base task.", config)
            expected_version = revision_id("coder", update["new"])
            self.assertIn(update["new"], effective)
            self.assertEqual(metadata["prompt_version"], expected_version)
            self.assertTrue(metadata["prompt_override_active"])
            self.assertEqual(metadata["prompt_hash"], apply_role_prompt("coder", "Base task.", config)[1]["prompt_hash"])

            agent.rollback(proposal.patch_id)
            restored, metadata = apply_role_prompt("coder", "Base task.", config)
            self.assertEqual(restored, "Base task.")
            self.assertEqual(metadata["prompt_version"], "builtin")

    def test_corrupt_prompt_config_keeps_builtin_prompt_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.prompts.json"
            path.write_text('{broken json', encoding="utf-8")
            prompt, metadata = apply_role_prompt("reviewer", "Base task.", path)
            self.assertEqual(prompt, "Base task.")
            self.assertEqual(metadata["prompt_version"], "builtin")
            self.assertEqual(metadata["prompt_config_error"], "JSONDecodeError")

    def test_prompt_update_rejects_stale_old_text_and_unknown_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "harness.prompts.json").write_text(
                '{"schema_version": 1, "roles": {}}\n', encoding="utf-8")
            base = {"action": "update_prompt", "target": "coder", "old": "stale",
                    "new": "Use a precise test.", "reason": "x"}
            with self.assertRaisesRegex(ValueError, "old prompt text"):
                update_to_diff(repo, base)
            base.update(target="unknown role", old="")
            with self.assertRaisesRegex(ValueError, "registered agent role"):
                update_to_diff(repo, base)

    def test_prompt_only_intervention_activates_next_call_without_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            config = repo / "harness.prompts.json"
            config.write_text('{"schema_version": 1, "roles": {}}\n', encoding="utf-8")
            scores = repo / "scores.jsonl"
            request = {"harness_requests": [{"text": "coder needs more focused guidance"}]}
            scores.write_text(json.dumps({"id": 1, **request}) + "\n" +
                              json.dumps({"id": 2, **request}) + "\n", encoding="utf-8")
            loop = HarnessImprovementLoop(repo, model="toy", threshold=2)
            loop.agent.test_command = ("python", "-c", "pass")
            update = {
                "action": "update_prompt", "target": "coder", "old": "",
                "new": "Prefer the smallest edit that preserves verified behavior.",
                "reason": "Repeated broad edits damage existing cases.",
                "use_case": "Repeated broad edits",
                "activation_point": "next coder call",
                "expected_effect": "Focused edits retain passing behavior",
                "replay_check": "Replay the original synthetic failure",
            }
            def generate_prompt_update(*_args, **_kwargs):
                loop.last_update = update
                return update_to_diff(repo, update)
            loop._generate = generate_prompt_update

            result = loop.run(scores, checkpoint=True, block=3)
            self.assertEqual(result["action"], "update_prompt")
            self.assertFalse(result["restart_required"])
            self.assertEqual(result["hot_load_status"], "next_call")
            effective, metadata = apply_role_prompt("coder", "Next call.", config)
            self.assertIn(update["new"], effective)
            self.assertEqual(result["prompt_version"], metadata["prompt_version"])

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

    def test_promoted_issue_reopens_when_the_request_recurs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "harness.py").write_text("VALUE = 1\n")
            scores = root / "scores.jsonl"
            request_text = "wire text validator into the caller"
            rows = [{"id": i, "harness_requests": [{"text": request_text}]}
                    for i in range(1, 4)]
            scores.write_text("\n".join(json.dumps(row) for row in rows))
            request = collect_requests(scores)[0]
            sim = root / "sim.jsonl"
            sim.write_text(json.dumps({
                "kind": "harness_to_harness_promoted",
                "request_id": request.request_id,
                "patch_id": "prior-patch",
                "request_count": 2,
            }) + "\n")
            loop = HarnessImprovementLoop(root, model="toy", threshold=2)
            loop.agent.test_command = ("python", "-c", "pass")
            seen = {}
            def generate(req, model=None, retry_reason=""):
                seen["reason"] = retry_reason
                return """diff --git a/harness.py b/harness.py
--- a/harness.py
+++ b/harness.py
@@ -1 +1 @@
-VALUE = 1
+VALUE = 2
"""
            loop._generate = generate
            # The new request occurrence should open a follow-up attempt.
            result = loop.run(scores, checkpoint=True, block=8, sim_path=sim)
            self.assertEqual(result["status"], "promoted")
            self.assertIn("did not resolve", seen["reason"])
            self.assertEqual((root / "harness.py").read_text(), "VALUE = 2\n")

    def test_fixer_history_is_scoped_to_the_same_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sim = root / "sim.jsonl"
            ledger = root / "harness-learning.jsonl"
            sim.write_text("", encoding="utf-8")
            ledger.write_text("\n".join(json.dumps(row) for row in (
                {"role": "harness", "event": "intervention", "request_id": "r1",
                 "status": "promoted", "patch_id": "p1", "replay_missed": ["case-a"]},
                {"role": "harness", "event": "intervention", "request_id": "r2",
                 "status": "promoted", "patch_id": "p2"},
                {"role": "coder", "event": "intervention", "request_id": "r1",
                 "status": "promoted", "patch_id": "p3"},
            )) + "\n", encoding="utf-8")
            loop = HarnessImprovementLoop(root, model="toy")
            history = loop._load_intervention_history(sim, "r1")
            self.assertIn("p1", history)
            self.assertIn("case-a", history)
            self.assertNotIn("p2", history)
            self.assertNotIn("p3", history)

    def test_orphan_plugin_queues_integration_and_keeps_loop_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "harness").mkdir(parents=True)
            (root / "solve_mode.py").write_text("VALUE = 1\n")
            scores = root / "scores.jsonl"
            text = "provide a text-structure validation tool"
            scores.write_text("\n".join(json.dumps({
                "id": i, "harness_requests": [{"text": text}]}) for i in range(2)) + "\n")
            sim = root / "sim.jsonl"
            loop = HarnessImprovementLoop(root, model="toy", threshold=2)
            loop.agent.test_command = ("python", "-c", "pass")
            plugin_patch = ("--- /dev/null\n+++ b/harness/example_plugin.py\n"
                            "@@ -0,0 +1,3 @@\n"
                            "+class Plugin:\n"
                            "+    def run(self, value): return value + 1\n"
                            "+def example_plugin(context, options): return Plugin()\n")
            integration_patch = ("--- a/solve_mode.py\n+++ b/solve_mode.py\n"
                                 "@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n")
            patches = iter((plugin_patch, integration_patch))
            loop._generate = lambda *args: next(patches)
            first = loop.run(scores, checkpoint=True, block=3, sim_path=sim)
            self.assertEqual(first["status"], "integration_pending")
            self.assertFalse(first["restart_required"])
            queued = json.loads(sim.read_text().splitlines()[-1])
            self.assertEqual(queued["kind"], "harness_to_harness_followup")
            self.assertEqual(queued["parent_request_id"], first["request_id"])
            self.assertIn("active solver call site", queued["request"])
            second = loop.run(scores, checkpoint=True, block=4, sim_path=sim)
            self.assertEqual(second["status"], "promoted")
            self.assertEqual(second["request_kind"], "integration_followup")
            self.assertEqual(second["parent_request_id"], first["request_id"])
            self.assertEqual(second["files"], ["solve_mode.py"])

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
