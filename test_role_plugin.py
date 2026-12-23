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
        self.assertEqual(role.generate("ping", seed=1)[0], "fast:ping")
        ctx.close()
