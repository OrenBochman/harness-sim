"""Replayable state/action records shared by harness policies."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PolicyState:
    """Information available before a policy chooses an action."""
    available: tuple[str, ...]
    current: str | None = None
    forecast: bool = False
    parent: str | int | None = None
    context: dict[str, Any] = field(default_factory=dict)

    def record(self) -> dict[str, Any]:
        return asdict(self) | {'available': list(self.available)}


@dataclass(frozen=True)
class PolicyAction:
    """A policy decision, suitable for an event or replay ledger."""
    action: str | None
    policy: str
    version: str = '1'
    probability: float | None = None
    state: dict[str, Any] = field(default_factory=dict)

    def record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PolicyOutcome:
    """Outcome fed back after the selected action completes."""
    action: str | None
    success: bool
    seconds: float
    switched: bool = False
    reward: float | None = None

    def record(self) -> dict[str, Any]:
        return asdict(self)
