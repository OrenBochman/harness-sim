"""Low-risk YAML configuration for runtime policy values."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def load(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in ('.yaml', '.yml'):
        try:
            import yaml
            value = yaml.safe_load(text)
        except ImportError as exc:
            raise RuntimeError("YAML configuration requires PyYAML") from exc
    else:
        import json
        value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("runtime configuration must be a mapping")
    return validate(value)


def validate(value: dict[str, Any]) -> dict[str, Any]:
    """Reject unsafe or misspelled policy values before a run starts."""
    roles = value.get('roles', {})
    if not isinstance(roles, dict):
        raise ValueError('runtime roles must be a mapping')
    for role, settings in roles.items():
        if not isinstance(settings, dict):
            raise ValueError(f'role settings must be a mapping: {role}')
        if 'limit' in settings and (type(settings['limit']) is not int or not 1 <= settings['limit'] <= 4096):
            raise ValueError(f'invalid role limit: {role}')
        if 'temperature' in settings and (not isinstance(settings['temperature'], (int, float))
                                          or not 0 <= settings['temperature'] <= 2):
            raise ValueError(f'invalid role temperature: {role}')
        if 'thinking' in settings and not isinstance(settings['thinking'], bool):
            raise ValueError(f'invalid role thinking flag: {role}')
    recovery = value.get('recovery', {})
    if not isinstance(recovery, dict):
        raise ValueError('runtime recovery must be a mapping')
    retries = recovery.get('contract_retries', 1)
    backoff = recovery.get('contract_backoff', .25)
    if type(retries) is not int or not 0 <= retries <= 5:
        raise ValueError('invalid contract retry count')
    if not isinstance(backoff, (int, float)) or not 0 <= backoff <= 60:
        raise ValueError('invalid contract retry backoff')
    return value
