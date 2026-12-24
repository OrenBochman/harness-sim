"""Validated, role-scoped prompt revisions loaded at each agent-call boundary."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def revision_id(role: str, text: str) -> str:
    """Return a stable content address for one role-specific prompt modifier."""
    return hashlib.sha256((role + "\0" + text).encode("utf-8")).hexdigest()[:20]


def _load(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if source.is_symlink():
        raise ValueError("prompt config must not be a symlink")
    if not source.exists():
        return {"schema_version": 1, "roles": {}}
    value = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("unsupported prompt config")
    roles = value.get("roles")
    if not isinstance(roles, dict):
        raise ValueError("prompt roles must be a mapping")
    for role, item in roles.items():
        if not isinstance(role, str) or not isinstance(item, dict):
            raise ValueError("invalid prompt role entry")
        text = item.get("text")
        version = item.get("version")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError(f"invalid prompt text for role {role}")
        if version != revision_id(role, text):
            raise ValueError(f"prompt version hash mismatch for role {role}")
    return value


def apply_role_prompt(role: str, prompt: str,
                      path: str | Path = "harness.prompts.json") -> tuple[str, dict[str, Any]]:
    """Apply the current role modifier and report hashes for the exact call."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    try:
        config = _load(path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        prompt_hash = hashlib.sha256((role + "\0" + prompt).encode("utf-8")).hexdigest()
        return prompt, {
            "role": role, "prompt_version": "builtin", "prompt_hash": prompt_hash,
            "prompt_override_active": False, "prompt_config_error": type(exc).__name__,
        }
    item = config["roles"].get(role)
    modifier = item["text"] if item else ""
    effective = prompt
    if modifier:
        effective += "\n\nROLE GUIDANCE REVISION (" + item["version"] + "):\n" + modifier
    prompt_hash = hashlib.sha256((role + "\0" + effective).encode("utf-8")).hexdigest()
    return effective, {
        "role": role,
        "prompt_version": item["version"] if item else "builtin",
        "prompt_hash": prompt_hash,
        "prompt_override_active": bool(item),
    }
