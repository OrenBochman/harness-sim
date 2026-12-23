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


ROLE_POLICIES = {
    "planner": RolePolicy(180, .25, True, True),
    "test": RolePolicy(300, .25, True, True),
    "reviewer": RolePolicy(230, .25, True, True),
    "harness": RolePolicy(90, .25, True, True),
    "mutation inventor": RolePolicy(128, .25, True, True),
    "runtime specialist": RolePolicy(64, .25, True, True),
    "coder": RolePolicy(1100, .35, False, False),
    "local coder": RolePolicy(640, .35, False, False),
}


def policy_for(role: str, *, limit: int | None = None,
               temperature: float | None = None, thinking: bool | None = None,
               structured: bool | None = None) -> RolePolicy:
    base = ROLE_POLICIES.get(role, RolePolicy(560, .25, False, False))
    return RolePolicy(limit if limit is not None else base.limit,
                      temperature if temperature is not None else base.temperature,
                      thinking if thinking is not None else base.thinking,
                      structured if structured is not None else base.structured)
