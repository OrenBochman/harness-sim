"""Durable, compact inbox for harness improvement requests."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from datetime import datetime, timezone


@dataclass(frozen=True)
class FeedbackCard:
    request_id: str
    request: str
    source_attempt: int | None
    book: int | None
    model: str | None
    role: str
    repetitions: int = 1
    priority: str = 'normal'
    status: str = 'pending'
    updated: str = ''


class Inbox:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def submit(self, request: str, *, source_attempt=None, book=None,
               model=None, role='coder', priority='normal') -> FeedbackCard:
        text = str(request).strip()[:2000]
        if not text:
            raise ValueError('feedback request must be non-empty')
        key = sha256(text.casefold().encode()).hexdigest()[:16]
        rows = self._read()
        existing = next((r for r in rows if r['request_id'] == key), None)
        now = datetime.now(timezone.utc).isoformat()
        if existing:
            existing['repetitions'] = int(existing.get('repetitions', 1)) + 1
            existing['priority'] = 'high' if existing['repetitions'] >= 3 else priority
            existing.update(source_attempt=source_attempt, book=book, model=model,
                            role=role, updated=now)
            card = FeedbackCard(**existing)
            rows = [asdict(card) if r['request_id'] == key else r for r in rows]
        else:
            card = FeedbackCard(key, text, source_attempt, book, model, role,
                                priority=priority, updated=now)
            rows.append(asdict(card))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text('\n'.join(json.dumps(r, sort_keys=True) for r in rows)+'\n')
        temporary.replace(self.path)
        return card

    def pending(self):
        return [FeedbackCard(**r) for r in self._read() if r.get('status') == 'pending']

    def _read(self):
        if not self.path.is_file():
            return []
        rows = []
        for line in self.path.read_text(errors='replace').splitlines():
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and value.get('request_id'):
                rows.append(value)
        return rows
