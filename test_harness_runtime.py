import sys
import tempfile
import types
import unittest
from pathlib import Path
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

    def test_failed_hot_swap_keeps_current_plugin(self):
        module = types.ModuleType("test_runtime_stable_plugin")
        class Agent:
            def generate(self, prompt, **kwargs): return "old:" + prompt
        module.plugin = lambda ctx, options: Agent()
        sys.modules[module.__name__] = module
        ctx = Context()
        ctx.plugin("test_runtime_stable_plugin:plugin", name="agent")
        with self.assertRaises(ModuleNotFoundError):
            ctx.hot_swap("missing_runtime_plugin:plugin", name="agent")
        self.assertEqual(ctx.get("agent").generate("ping"), "old:ping")
        ctx.close()

    def test_hot_swap_loads_new_module_without_dropping_old_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            module_path = root / "runtime_hot_plugin.py"
            module_path.write_text(
                "class Plugin:\n"
                "    def __init__(self, context, options): self.label = options['label']\n"
                "    def run(self, value): return self.label + ':' + value\n"
                "def factory(context, options):\n"
                "    if options.get('fail'): raise RuntimeError('candidate failed')\n"
                "    return Plugin(context, options)\n",
                encoding="utf-8")
            sys.path.insert(0, tmp)
            sys.modules.pop("runtime_hot_plugin", None)
            try:
                ctx = Context()
                ctx.plugin("runtime_hot_plugin:factory", {"label": "old"}, name="work")
                with self.assertRaisesRegex(RuntimeError, "candidate failed"):
                    ctx.hot_swap("runtime_hot_plugin:factory", {
                        "label": "bad", "fail": True}, name="work")
                self.assertEqual(ctx.get("work").run("ok"), "old:ok")
                module_path.write_text(
                    "class Plugin:\n"
                    "    def __init__(self, context, options): self.label = options['label']\n"
                    "    def run(self, value): return self.label.upper() + ':' + value\n"
                    "def factory(context, options): return Plugin(context, options)\n",
                    encoding="utf-8")
                swapped = ctx.hot_swap("runtime_hot_plugin:factory", {"label": "new"}, name="work")
                self.assertEqual(swapped.value.run("ok"), "NEW:ok")
                self.assertIs(ctx.get("work"), swapped.value)
                ctx.close()
            finally:
                sys.path.remove(tmp)
                sys.modules.pop("runtime_hot_plugin", None)
