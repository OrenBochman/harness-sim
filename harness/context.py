from __future__ import annotations

from dataclasses import dataclass
import importlib
import json
from pathlib import Path
import inspect
import sys
from typing import Any, Callable


@dataclass
class PluginContext:
    """Lifecycle handle returned by :meth:`Context.plugin`."""
    context: "Context"
    name: str
    value: Any
    _disposed: bool = False

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        disposer = getattr(self.value, "dispose", None) or getattr(self.value, "close", None)
        if callable(disposer):
            disposer()
        # A newer handle may already have replaced this one. Disposing the old
        # instance must not remove the replacement from the live context.
        if self.context._handles.get(self.name) is self:
            self.context._plugins.pop(self.name, None)
            self.context._handles.pop(self.name, None)

    def __enter__(self) -> Any:
        return self.value

    def __exit__(self, *_: object) -> None:
        self.dispose()


class Context:
    """Registry and shared state for one harness session."""

    def __init__(self, *, state: dict[str, Any] | None = None):
        self.state = {} if state is None else state
        self._plugins: dict[str, Any] = {}
        self._handles: dict[str, PluginContext] = {}

    @classmethod
    def for_agent(cls, model: str, *, contracts: dict[str, dict[str, Any]] | None = None,
                  limit: int = 900, state: dict[str, Any] | None = None) -> "Context":
        """Create the standard model + contract runtime used by agent roles."""
        context = cls(state=state)
        context.plugin("plugins:ollama_plugin", {"model": model, "limit": limit})
        context.plugin("plugins:baml_plugin", {"contracts": contracts or {}})
        return context

    @property
    def plugins(self) -> dict[str, Any]:
        return dict(self._plugins)

    def get(self, name: str, default: Any = None) -> Any:
        return self._plugins.get(name, default)

    def plugin(self, spec: str, options: dict[str, Any] | None = None,
               *, name: str | None = None) -> PluginContext:
        """Load a ``module:function`` plugin and hot-swap an existing name."""
        return self._mount(spec, options, name=name, reload_module=False)

    def hot_swap(self, spec: str, options: dict[str, Any] | None = None,
                 *, name: str | None = None) -> PluginContext:
        """Reload and replace one plugin without dropping the current instance first.

        A candidate factory is resolved and constructed before the current
        handle is disposed. If import or construction fails, the old plugin
        remains registered and usable.
        """
        return self._mount(spec, options, name=name, reload_module=True)

    def _mount(self, spec: str, options: dict[str, Any] | None, *,
               name: str | None, reload_module: bool) -> PluginContext:
        if not isinstance(spec, str) or spec.count(":") != 1:
            raise ValueError("plugin must be a module:function string")
        module_name, function_name = spec.split(":")
        if not module_name or not function_name:
            raise ValueError("plugin must be a module:function string")
        importlib.invalidate_caches()
        module = importlib.import_module(module_name)
        if reload_module and module_name in sys.modules:
            module = importlib.reload(module)
        factory: Callable[..., Any] = getattr(module, function_name)
        plugin_name = name or function_name
        options = dict(options or {})
        # Select the supported calling convention without catching a
        # TypeError raised *inside* a plugin factory.
        parameters = list(inspect.signature(factory).parameters.values())
        positional = [p for p in parameters
                      if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        accepts_varargs = any(p.kind is p.VAR_POSITIONAL for p in parameters)
        if accepts_varargs or len(positional) >= 2:
            value = factory(self, options)
        elif len(positional) == 1:
            value = factory(options)
        else:
            value = factory()
        handle = PluginContext(self, plugin_name, value)
        old = self._handles.get(plugin_name)
        # Publish the replacement first. The old disposer can then safely
        # unwind its own effects without removing the new registration.
        self._plugins[plugin_name] = value
        self._handles[plugin_name] = handle
        if old is not None:
            old.dispose()
        return handle

    def close(self) -> None:
        for handle in list(self._handles.values()):
            handle.dispose()

    def load_manifest(self, path: str | Path) -> list[PluginContext]:
        """Load plugin entries from a small JSON manifest.

        YAML can be converted to the same shape by a caller without making the
        core runtime depend on a YAML package.
        """
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
        entries = manifest.get("plugins", [])
        if not isinstance(entries, list):
            raise ValueError("manifest plugins must be a list")
        handles = []
        for entry in entries:
            if not isinstance(entry, dict) or "path" not in entry:
                raise ValueError("each manifest plugin needs a path")
            handles.append(self.plugin(entry["path"], entry.get("options", {}),
                                      name=entry.get("name")))
        return handles
