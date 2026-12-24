import unittest
import sys
import types

from harness import Context


class ToolPluginTests(unittest.TestCase):
    def test_preflight_plugin_delegates_deterministic_check(self):
        module = types.ModuleType("implementation")
        module.run = lambda code, pages, contract=None: ([[0, "a", "b"]], None)
        module.preflight = lambda code, cases, fixture=None: None
        module.check = lambda *args, **kwargs: (args[0], [], [])
        sys.modules["implementation"] = module
        ctx = Context()
        ctx.plugin("plugins:preflight_plugin")
        tool = ctx.get("preflight_plugin")
        rows, fault = tool.run("def extract(pages): return [[0, 'a', 'b']]", ["<body/>"], "list")
        self.assertEqual(rows, [[0, "a", "b"]])
        self.assertIsNone(fault)
        ctx.close()

    def test_fishbone_and_skill_plugins_are_read_only_adapters(self):
        ctx = Context()
        ctx.plugin("plugins:fishbone_plugin")
        ctx.plugin("plugins:skill_plugin")
        chart = {"issue": "x", "nodes": {}, "active": None, "resolved": False}
        self.assertIn("ishikawa-beta", ctx.get("fishbone_plugin").mermaid(chart))
        self.assertTrue(ctx.get("skill_plugin").get("planning"))
        ctx.close()
