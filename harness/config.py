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
    return value
