"""Strict BAML-style response contracts for harness agents."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

EDIT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["file", "old", "new", "reason"],
    "properties": {
        "file": {"type": "string", "minLength": 1, "maxLength": 160},
        "old": {"type": "string", "minLength": 1, "maxLength": 12000},
        "new": {"type": "string", "minLength": 1, "maxLength": 12000},
        "reason": {"type": "string", "minLength": 1, "maxLength": 500},
    },
}


@dataclass(frozen=True)
class EditProposal:
    file: str
    old: str
    new: str
    reason: str


def parse_edit_response(answer: str) -> EditProposal:
    """Parse and validate the exact JSON contract independently of Ollama."""
    text = answer.strip()
    match = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S | re.I)
    if match:
        text = match.group(1).strip()
    try:
        value: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("BAML contract violation: expected one JSON object") from exc
    if not isinstance(value, dict):
        raise ValueError("BAML contract violation: response is not an object")
    required = set(EDIT_SCHEMA["required"])
    if set(value) != required:
        raise ValueError("BAML contract violation: fields must be exactly file, old, new, reason")
    if any(not isinstance(value[k], str) or not value[k].strip() for k in required):
        raise ValueError("BAML contract violation: all fields must be non-empty strings")
    if value["old"] == value["new"]:
        raise ValueError("BAML contract violation: old and new code are identical")
    return EditProposal(**{k: value[k] for k in required})


def parse_json_response(answer: str, schema: dict[str, Any]) -> dict[str, Any]:
    """Validate a small JSON-schema subset locally, after generation."""
    text = answer.strip()
    match = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S | re.I)
    if match:
        text = match.group(1).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("BAML contract violation: expected one JSON object") from exc
    if schema.get("type") == "object" and not isinstance(value, dict):
        raise ValueError("BAML contract violation: response is not an object")
    required = set(schema.get("required", []))
    if not required.issubset(value):
        raise ValueError("BAML contract violation: missing required fields")
    properties = schema.get("properties", {})
    if schema.get("additionalProperties") is False and set(value) - set(properties):
        raise ValueError("BAML contract violation: unexpected fields")
    def validate_value(name: str, item: Any, rule: dict[str, Any]) -> None:
        if rule.get("type") == "string" and not isinstance(item, str):
            raise ValueError(f"BAML contract violation: {name} must be a string")
        if rule.get("type") == "integer" and (type(item) is not int):
            raise ValueError(f"BAML contract violation: {name} must be an integer")
        if rule.get("type") == "array":
            if not isinstance(item, list):
                raise ValueError(f"BAML contract violation: {name} must be an array")
            if len(item) > rule.get("maxItems", 2**31):
                raise ValueError(f"BAML contract violation: {name} has too many items")
            child = rule.get("items")
            if child:
                for index, value in enumerate(item):
                    validate_value(f"{name}[{index}]", value, child)
        if "enum" in rule and item not in rule["enum"]:
            raise ValueError(f"BAML contract violation: {name} is not an allowed value")
        if isinstance(item, dict) and rule.get("type") == "object":
            required_child = set(rule.get("required", []))
            if not required_child.issubset(item):
                raise ValueError(f"BAML contract violation: {name} is missing fields")
            child_props = rule.get("properties", {})
            if rule.get("additionalProperties") is False and set(item) - set(child_props):
                raise ValueError(f"BAML contract violation: {name} has unexpected fields")
            for child_name, child_rule in child_props.items():
                if child_name in item:
                    validate_value(f"{name}.{child_name}", item[child_name], child_rule)

        if isinstance(item, str) and (len(item) < rule.get("minLength", 0)
                                      or len(item) > rule.get("maxLength", 2**31)):
            raise ValueError(f"BAML contract violation: {name} has invalid length")

    for name, rule in properties.items():
        if name not in value:
            continue
        validate_value(name, value[name], rule)
    return value
