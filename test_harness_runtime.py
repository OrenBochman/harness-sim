import sys
import types
import unittest
from harness import Context, run_agent


class HarnessRuntimeTests(unittest.TestCase):
    def test_for_agent_builds_standard_runtime(self):
        ctx = Context.for_agent("toy", contracts={"answer": {"type": "object"}})
        self.assertIn("ollama_plugin", ctx.plugins)
        self.assertIn("baml_plugin", ctx.plugins)
        self.assertIn("answer", ctx.get("baml_plugin").contracts)
        ctx.close()

    def test_load_call_and_hot_swap(self):
        module = types.ModuleType("test_runtime_plugins")
        disposed = []
        class Agent:
            def __init__(self, label): self.label = label
            def generate(self, prompt, **kwargs): return self.label + ":" + prompt
            def dispose(self): disposed.append(self.label)
        def plugin(ctx, options): return Agent(options["label"])
        module.plugin = plugin
        sys.modules[module.__name__] = module
        ctx = Context()
        ctx.plugin("test_runtime_plugins:plugin", {"label": "a"}, name="ollama_plugin")
        self.assertEqual(run_agent(ctx, "ping"), "a:ping")
        ctx.plugin("test_runtime_plugins:plugin", {"label": "b"}, name="ollama_plugin")
        self.assertEqual(run_agent(ctx, "ping"), "b:ping")
        self.assertEqual(disposed, ["a"])
        ctx.close()
        self.assertEqual(disposed, ["a", "b"])

    def test_invalid_plugin_spec(self):
        with self.assertRaises(ValueError): Context().plugin("not-a-spec")
