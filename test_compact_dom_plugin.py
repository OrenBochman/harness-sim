import sys
import types
import unittest

from harness import Context


class CompactDomPluginTests(unittest.TestCase):
    def test_dom_operations_are_delegated(self):
        module = types.ModuleType("compact_dom")
        module.scan = lambda pages, expected: {"scan": True}
        module.brief = lambda report: "brief"
        module.detail = lambda report, argument: {"detail": argument}
        module.selector = lambda pages, expected, css: {"css": css}
        module.pair_candidate = lambda report: "candidate"
        sys.modules["compact_dom"] = module
        ctx = Context()
        ctx.plugin("plugins:compact_dom_plugin")
        tool = ctx.get("compact_dom_plugin")
        self.assertEqual(tool.scan([], []), {"scan": True})
        self.assertEqual(tool.brief({}), "brief")
        self.assertEqual(tool.detail({}, "gaps"), {"detail": "gaps"})
        self.assertEqual(tool.selector([], [], "p"), {"css": "p"})
        self.assertEqual(tool.pair_candidate({}), "candidate")
        ctx.close()
