import sys
import types
import unittest

from harness import Context


class StructuralPluginTests(unittest.TestCase):
    def test_structural_calls_are_delegated(self):
        module = types.ModuleType("structural")
        module.structure = lambda pages, expected: {"ok": "structure"}
        module.landmarks = lambda pages, expected: {"ok": "landmarks"}
        module.probe = lambda pages, expected, selector: {"selector": selector}
        module.alternatives = lambda report: iter(["candidate"])
        sys.modules["structural"] = module
        ctx = Context()
        ctx.plugin("plugins:structural_plugin")
        tool = ctx.get("structural_plugin")
        self.assertEqual(tool.structure([], []), {"ok": "structure"})
        self.assertEqual(tool.landmarks([], []), {"ok": "landmarks"})
        self.assertEqual(tool.probe([], [], "p"), {"selector": "p"})
        self.assertEqual(list(tool.alternatives({})), ["candidate"])
        ctx.close()
