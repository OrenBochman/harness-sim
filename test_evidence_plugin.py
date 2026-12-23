import unittest

from harness import Context


class Archive:
    def advice(self, *args): return {"kind": "sim", "args": args}
    def tests(self, *args): return [{"kind": "test", "args": args}]


class EvidencePluginTests(unittest.TestCase):
    def test_archive_access_is_plugin_bound(self):
        ctx = Context()
        ctx.plugin("plugins:evidence_plugin", {"archive": Archive()})
        tool = ctx.get("evidence_plugin")
        self.assertEqual(tool.search("x", 1, "issue", "leaf", "model", 2)["kind"], "sim")
        self.assertEqual(tool.tests("x", 1, "issue", "leaf")[0]["kind"], "test")
        ctx.close()
