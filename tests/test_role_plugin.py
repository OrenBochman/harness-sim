import sys
import types
import unittest

from harness import Context


class RolePluginTests(unittest.TestCase):
    def test_role_plugin_derives_registry_defaults(self):
        ctx = Context()
        ctx.plugin('plugins:role_plugin', {'model': 'local', 'role': 'planner'})
        role = ctx.get('role_plugin')
        self.assertEqual(role.role, 'planner')
        self.assertEqual(role.limit, 180)
        self.assertTrue(role.think)
        self.assertTrue(role.validate)
        self.assertIn('fishbone', role.allowed_tools)
        ctx.close()

    def test_role_metadata_and_generation_boundary(self):
        module = types.ModuleType("sim_trial")
        module.generate = lambda model, prompt, seed, temperature, limit, **kw: (
            f"{model}:{prompt}", {"eval_count": 1})
        sys.modules["sim_trial"] = module
        ctx = Context()
        ctx.plugin("plugins:agent_role_plugin", {
            "model": "fast", "role": "planner", "limit": 64, "think": True})
        role = ctx.get("agent_role_plugin")
        self.assertEqual(role.role, "planner")
        self.assertEqual(role.allowed_tools, ())
        self.assertEqual(role.generate("ping", seed=1)[0], "fast:ping")
        ctx.close()

    def test_structured_role_rejects_invalid_response(self):
        module = types.ModuleType("sim_trial")
        module.generate = lambda *args, **kw: ("not json", {})
        sys.modules["sim_trial"] = module
        ctx = Context()
        ctx.plugin("plugins:agent_role_plugin", {
            "model": "fast", "role": "reviewer", "validate": True})
        with self.assertRaises(ValueError):
            ctx.get("agent_role_plugin").generate(
                "review", seed=1,
                schema={"type": "object", "required": ["outcome"],
                        "properties": {"outcome": {"type": "string"}}})
        ctx.close()

    def test_contract_failure_retries_with_correction_prompt(self):
        module = types.ModuleType("sim_trial")
        prompts = []
        def generate(model, prompt, seed, temperature, limit, **kw):
            prompts.append(prompt)
            return ('not json', {}) if len(prompts) == 1 else ('{"answer":"ok"}', {'eval_count': 2})
        module.generate = generate
        sys.modules["sim_trial"] = module
        ctx = Context()
        ctx.plugin("plugins:agent_role_plugin", {
            "model": "fast", "role": "planner", "validate": True,
            "contract_retries": 1, "contract_backoff": 0, "remaining_budget": 42})
        answer, usage = ctx.get("agent_role_plugin").generate(
            "plan", seed=1, schema={"type": "object", "required": ["answer"],
                                    "properties": {"answer": {"type": "string"}}})
        self.assertEqual(answer, '{"answer":"ok"}')
        self.assertEqual(usage["contract_retries"], 1)
        self.assertEqual(usage["contract_failures"], 1)
        self.assertEqual(usage["contract_input_tokens"], 0)
        self.assertIn("Remaining context/evidence budget: 42", prompts[1])
        ctx.close()
