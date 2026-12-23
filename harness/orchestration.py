"""Small orchestration boundary for episode events and checkpoints."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


class EpisodeCoordinator:
    def __init__(self, folder: str | Path, events=None):
        self.folder = Path(folder)
        self.events = events

    def event(self, kind: str, **payload: Any):
        if self.events is None:
            return None
        return self.events.emit(kind, **payload)

    def checkpoint(self, **state: Any):
        """Atomically publish the latest resumable episode state."""
        target = self.folder / 'episode-checkpoint.json'
        value = {'timestamp': datetime.now(timezone.utc).isoformat(), **state}
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps(value, sort_keys=True))
        temporary.replace(target)
        return value
