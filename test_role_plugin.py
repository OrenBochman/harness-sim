import sys
import types
import unittest

from harness import Context


class RolePluginTests(unittest.TestCase):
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
