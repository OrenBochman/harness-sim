"""Configuration for active agent roles.

The solver still owns task-specific prompts. This module owns only reusable
runtime policy: default budget, temperature, and whether a role may think.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RolePolicy:
    limit: int
    temperature: float
    thinking: bool
    structured: bool
    tools: tuple[str, ...]


ROLE_POLICIES = {
    "planner": RolePolicy(180, .25, True, True, ('sim_search', 'fishbone', 'test_query', 'dom', 'css', 'skill')),
    "test": RolePolicy(300, .25, True, True, ('test_query', 'fishbone', 'skill')),
    "reviewer": RolePolicy(230, .25, True, True, ('test_query', 'fishbone', 'sim_search', 'skill')),
    "harness": RolePolicy(90, .25, True, True, ('sim_search', 'fishbone', 'reports', 'skill')),
    "mutation inventor": RolePolicy(128, .25, True, True, ('fishbone', 'sim_search', 'skill')),
    "runtime specialist": RolePolicy(64, .25, True, True, ('test_query', 'fishbone', 'skill')),
    "coder": RolePolicy(1100, .35, False, False, ('tests', 'previous', 'reports', 'skill')),
    "local coder": RolePolicy(640, .35, False, False, ('tests', 'previous', 'reports', 'skill')),
}


def configure(values: dict[str, dict]) -> None:
    """Apply safe scalar policy overrides from runtime configuration."""
    for role, override in values.items():
        if role not in ROLE_POLICIES or not isinstance(override, dict):
            continue
        base = ROLE_POLICIES[role]
        ROLE_POLICIES[role] = RolePolicy(
            int(override.get('limit', base.limit)),
            float(override.get('temperature', base.temperature)),
            bool(override.get('thinking', base.thinking)),
            bool(override.get('structured', base.structured)),
            tuple(override.get('tools', base.tools)))


def policy_for(role: str, *, limit: int | None = None,
               temperature: float | None = None, thinking: bool | None = None,
               structured: bool | None = None) -> RolePolicy:
    base = ROLE_POLICIES.get(role, RolePolicy(560, .25, False, False, ()))
    return RolePolicy(limit if limit is not None else base.limit,
                      temperature if temperature is not None else base.temperature,
                      thinking if thinking is not None else base.thinking,
                      structured if structured is not None else base.structured,
                      base.tools)
