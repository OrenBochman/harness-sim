"""Typed, reversible lifecycle for harness repair episodes."""
from __future__ import annotations

from dataclasses import dataclass, field
from time import monotonic
from typing import Any


STATES = ('diagnose', 'test', 'patch', 'validate', 'canary', 'promote', 'rollback', 'failed')


@dataclass
class RepairEpisode:
    request_id: str
    state: str = 'diagnose'
    events: list[dict[str, Any]] = field(default_factory=list)
    started: float = field(default_factory=monotonic)
    patch_id: str | None = None

    def transition(self, state: str, **details: Any) -> None:
        if state not in STATES:
            raise ValueError(f'unknown repair state: {state}')
        allowed = {
            'diagnose': {'test', 'failed'}, 'test': {'patch', 'failed'},
            'patch': {'validate', 'failed'}, 'validate': {'canary', 'rollback', 'failed'},
            'canary': {'promote', 'rollback', 'failed'},
            'promote': set(), 'rollback': {'diagnose'}, 'failed': {'diagnose'},
        }
        if state != self.state and state not in allowed[self.state]:
            raise ValueError(f'invalid repair transition: {self.state} -> {state}')
        self.state = state
        self.events.append(dict(state=state, seconds=round(monotonic()-self.started, 3), **details))

    def fail(self, reason: str) -> None:
        self.transition('failed', reason=reason[:500])

    def summary(self) -> dict[str, Any]:
        return dict(request_id=self.request_id, state=self.state,
                    patch_id=self.patch_id, events=list(self.events),
                    seconds=round(monotonic()-self.started, 3))
