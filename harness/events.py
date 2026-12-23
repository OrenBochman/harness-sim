"""Small typed event envelope for runtime and dashboard consumers."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any
import json


@dataclass(frozen=True)
class RuntimeEvent:
    kind: str
    payload: dict[str, Any]
    timestamp: str = ''

    def record(self) -> dict[str, Any]:
        value = asdict(self)
        value['timestamp'] = self.timestamp or datetime.now(timezone.utc).isoformat()
        return value


def encode(event: RuntimeEvent) -> str:
    return json.dumps(event.record(), sort_keys=True, ensure_ascii=False)
