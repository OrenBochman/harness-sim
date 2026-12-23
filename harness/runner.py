from __future__ import annotations
from typing import Any
from .context import Context


def run_agent(ctx: Context, prompt: str, **kwargs: Any) -> str:
    """Run one turn through the registered agent plugin and return text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    contract = kwargs.pop("contract", None)
    plugin = ctx.get("ollama_plugin") or ctx.get("ollama") or ctx.get("agent")
    if plugin is None:
        raise RuntimeError("no agent plugin registered")
    method = getattr(plugin, "generate", None) or getattr(plugin, "call", None)
    if not callable(method):
        raise TypeError("agent plugin must expose generate or call")
    result = method(prompt, **kwargs)
    if isinstance(result, tuple):
        result = result[0]
    if not isinstance(result, str):
        raise TypeError("agent plugin returned a non-string response")
    if contract is not None:
        validator = ctx.get("baml_plugin") or ctx.get("baml")
        if validator is None:
            raise RuntimeError("a contract was requested but no BAML plugin is registered")
        validator.validate(result, contract)
    return result
