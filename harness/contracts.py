"""Named response contracts shared by runtime roles.

Schemas stay deliberately small. They constrain the boundary between a model
and the harness; semantic checks belong to the role that consumes the result.
"""
from __future__ import annotations

from typing import Any
import json

from baml_contracts import EDIT_SCHEMA
from baml_contracts import parse_json_response


def _object(required: list[str], properties: dict[str, Any], *, extra: bool = False) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": extra,
            "required": required, "properties": properties}


def string(max_length: int = 4000) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "maxLength": max_length}


CONTRACTS: dict[str, dict[str, Any]] = {
    "edit": EDIT_SCHEMA,
    "plan": _object(
        ["diagnosis", "leaf", "test", "edit", "prediction"],
        {name: string(2000) for name in ("diagnosis", "leaf", "test", "edit", "prediction")}),
    "test_spec": _object(
        ["pages", "rows"],
        {"pages": {"type": "array", "items": string(12000), "maxItems": 5},
         "rows": {"type": "array", "maxItems": 8, "items": _object(
             ["page", "word", "text"],
             {"page": {"type": "integer", "minimum": 0, "maximum": 5},
              "word": string(250), "text": string(250)})}}),
    "review": _object(
        ["conclusion", "fix", "action", "alternative", "complaint"],
        {"conclusion": string(1000), "fix": string(2000),
         "action": {"type": "string", "minLength": 1, "maxLength": 20,
                    "enum": ["split", "add", "issue", "keep"]},
         "alternative": string(1000), "complaint": string(1000)}),
    "fishbone_update": _object(
        ["action", "path", "evidence"],
        {"action": {"type": "string", "minLength": 1, "maxLength": 40},
         "path": string(500), "evidence": string(2000)}),
    "sim_request": _object(
        ["kind", "request", "priority"],
        {"kind": string(80), "request": string(2000),
         "priority": {"type": "string", "minLength": 1, "maxLength": 20}}),
    "harness_update": _object(
        ["action", "target", "old", "new", "reason", "use_case",
         "activation_point", "expected_effect", "replay_check"],
        {"action": {"type": "string", "minLength": 1, "maxLength": 40,
                    "description": "Use add_plugin only when new contains a complete valid Python module with a top-level function/class or named plugin registration. Implement the requested behavior; do not leave stubs, pass, NotImplementedError, or identity behavior. Imports alone do not implement a plugin. Use update_config for YAML configuration.",
                    "enum": ["update_prompt", "update_plugin", "add_plugin",
                             "update_config", "update_baml", "edit_file"]},
         "target": {"type": "string", "minLength": 1, "maxLength": 240,
                    "description": "For update_prompt, use a registered agent role. Otherwise use approved paths only: root harness files, direct Python modules under harness/, or harness/contracts.py. For add_plugin, provide a module name; the harness chooses harness/ and uses the final component if a path is supplied. Never target root-level harness.py."},
         "old": {"type": "string", "maxLength": 12000,
                 "description": "For existing files, copy an exact unique source snippet. For update_prompt, provide the exact current role modifier or empty if none. For add_plugin, leave empty."},
         "new": {"type": "string", "maxLength": 12000,
                 "description": "For update_prompt, provide concise role-specific guidance only. For add_plugin, provide Python source only, without Markdown fences or explanation. Otherwise provide the exact replacement snippet."},
         "reason": {"type": "string", "minLength": 1, "maxLength": 1000,
                    "description": "Explain why this edit addresses the root cause and how prior attempt evidence affects the choice."},
         "use_case": string(1000),
         "activation_point": string(500),
         "expected_effect": string(1000),
         "replay_check": string(1000)}),
}


def get_contract(name: str) -> dict[str, Any]:
    try:
        return CONTRACTS[name]
    except KeyError as exc:
        raise KeyError(f"unknown harness contract: {name}") from exc


def validate(name: str, value: dict[str, Any]) -> dict[str, Any]:
    """Validate a structured artifact at a runtime boundary."""
    if not isinstance(value, dict):
        raise ValueError(f"{name} contract requires an object")
    return parse_json_response(json.dumps(value), get_contract(name))


def planner_contract(tools: list[str], layouts: list[str], api: list[str]) -> dict[str, Any]:
    """Build the planner contract for the currently allowed evidence actions."""
    return _object(
        ["tool", "argument", "leaf", "drop", "complaint", "prediction", "layout", "api"],
        {"tool": {"type": "string", "minLength": 1, "enum": tools},
         "argument": string(2000), "leaf": string(80),
         "drop": {"type": "string", "minLength": 0, "maxLength": 120},
         "complaint": {"type": "string", "minLength": 0, "maxLength": 1000},
         "prediction": string(1000),
         "layout": {"type": "string", "minLength": 1, "enum": layouts},
         "api": {"type": "string", "minLength": 1, "enum": api}})


def test_spec_contract() -> dict[str, Any]:
    return CONTRACTS["test_spec"]
