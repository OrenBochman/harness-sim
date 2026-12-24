import sys
import types
import unittest
from harness import Context, run_agent


class BamlPluginTests(unittest.TestCase):
    def test_manifest_loads_contract_plugin(self):
        ctx = Context()
        handles = ctx.load_manifest("harness.manifest.json")
        self.assertEqual(len(handles), 2)
        self.assertIn("edit", ctx.get("baml_plugin").contracts)
        ctx.close()

    def test_validates_registered_contract(self):
        schema = {"type": "object", "additionalProperties": False,
                  "required": ["answer"], "properties": {"answer": {"type": "string", "minLength": 1}}}
        ctx = Context()
        ctx.plugin("plugins:baml_plugin", {"contracts": {"answer": schema}})
        self.assertEqual(ctx.get("baml_plugin").validate('{"answer":"ok"}', "answer")["answer"], "ok")
        with self.assertRaises(ValueError): ctx.get("baml_plugin").validate('{"answer":""}', "answer")

    def test_runner_rejects_invalid_contract_response(self):
        mod = types.ModuleType("baml_test_agent")
        mod.plugin = lambda ctx, options: type("Agent", (), {"generate": lambda self, p, **kw: "not json"})()
        sys.modules[mod.__name__] = mod
        schema = {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}}
        ctx = Context()
        ctx.plugin("baml_test_agent:plugin", name="ollama_plugin")
        ctx.plugin("plugins:baml_plugin")
        with self.assertRaises(ValueError): run_agent(ctx, "x", contract=schema)
