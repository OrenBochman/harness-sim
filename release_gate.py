"""
---
title: Release Gate
subtitle: Run the release checks for a harness change
description: The gate deliberately requires an explicit smoke command. That keeps a local synthetic test run from being mistaken for a real-book smoke run, and lets the operator choose the model, book and short budget appropriate for the machine.
---
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys

import dashboard


# Deterministic contract/runtime coverage.  The repository also contains
# integration tests that require an isolated worker, Ollama, or private book
# references; those belong in the explicit smoke check, not in this local
# compatibility gate.
COMPATIBILITY_MODULES = (
    "test_baml_contracts", "test_baml_plugin", "test_circuit",
    "test_contract_registry", "test_dashboard", "test_events",
    "test_learning_ledgers",
    "test_harness_runtime", "test_policy_plugin", "test_role_plugin",
    "test_runtime_config", "test_tool_plugins", "test_release_gate",
    "test_orchestration", "test_feedback", "test_harness_agent",
    "test_harness_replay", "test_hello", "test_hopper", "test_sim_links",
    "test_compact_dom_plugin", "test_evidence_plugin",
)
DEFAULT_COMPATIBILITY = (sys.executable, "-m", "unittest", "-q",
                         *COMPATIBILITY_MODULES)


class GateFailure(RuntimeError):
    """A release check failed and promotion must stop."""


def run_check(command, *, label, cwd, env, timeout):
    """Run one bounded check and raise a useful error on exit or timeout."""
    try:
        completed = subprocess.run(
            list(command), cwd=cwd, env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "").strip()
        raise GateFailure(f"{label} timed out after {timeout}s\n{output}") from exc
    if completed.returncode:
        output = completed.stdout.strip()
        raise GateFailure(f"{label} exited {completed.returncode}\n{output}")
    return completed.stdout


def dashboard_failure(root: Path) -> str | None:
    """Return the first dashboard freshness/completion blocker, if any."""
    old_root = dashboard.ROOT
    dashboard.ROOT = root
    try:
        state = dashboard.snapshot()
    finally:
        dashboard.ROOT = old_root
    if not state.get("runs"):
        return f"dashboard has no run under {root}"
    status = state.get("status")
    if status != "Complete":
        return f"dashboard is stale or incomplete (status={status!r})"
    if state.get("analytics") and not state["analytics"].get("archive_complete", True):
        return "dashboard archive is still warming"
    return None


def run_gate(*, smoke_command, compatibility_command=DEFAULT_COMPATIBILITY,
             cwd=None, dashboard_root=None, compatibility_timeout=300,
             smoke_timeout=300):
    """Run compatibility, smoke, and dashboard checks.

    ``smoke_command`` is intentionally caller supplied.  It should execute a
    short real-book run and write its dashboard artifacts below
    ``dashboard_root`` (normally ``experiments/runs``).
    """
    project = Path(cwd or Path(__file__).resolve().parent).resolve()
    root = Path(dashboard_root or project / "experiments" / "runs").resolve()
    env = os.environ.copy()
    env["HARNESS_RUNS_ROOT"] = str(root)

    run_check(compatibility_command, label="compatibility suite", cwd=project,
              env=env, timeout=compatibility_timeout)
    run_check(smoke_command, label="real-book smoke", cwd=project,
              env=env, timeout=smoke_timeout)
    blocker = dashboard_failure(root)
    if blocker:
        raise GateFailure(blocker)
    return root


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--smoke-command", required=True,
        help="quoted command for the bounded real-book smoke run",
    )
    parser.add_argument("--dashboard-root", type=Path,
                        help="run-artifact directory (default: experiments/runs)")
    parser.add_argument("--compatibility-timeout", type=int, default=300)
    parser.add_argument("--smoke-timeout", type=int, default=300)
    args = parser.parse_args(argv)
    if args.compatibility_timeout <= 0 or args.smoke_timeout <= 0:
        parser.error("timeouts must be positive")
    try:
        root = run_gate(
            smoke_command=shlex.split(args.smoke_command),
            dashboard_root=args.dashboard_root,
            compatibility_timeout=args.compatibility_timeout,
            smoke_timeout=args.smoke_timeout,
        )
    except (GateFailure, OSError, ValueError) as exc:
        print(f"RELEASE GATE BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(f"RELEASE GATE PASSED: compatibility, smoke, dashboard ({root})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
