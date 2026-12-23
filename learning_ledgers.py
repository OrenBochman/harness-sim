"""Role-specific learning ledgers for parser and harness decisions."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


ROLES = frozenset(("coder", "harness"))


def cohort_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Return bounded aggregate metrics for a before/after cohort."""
    rewards = [float(row["reward"]) for row in rows if row.get("reward") is not None]
    costs = [float(row["cost"]) for row in rows if row.get("cost") is not None]
    return {
        "n": len(rows),
        "mean_reward": round(sum(rewards) / len(rewards), 8) if rewards else None,
        "pass_rate": round(sum(row.get("status") in {"accepted", "promoted"}
                               for row in rows) / len(rows), 8) if rows else None,
        "cost": round(sum(costs), 8) if costs else None,
    }


class LearningLedger:
    """Append-only, idempotent records for one learning role."""

    def __init__(self, path: str | Path, role: str):
        if role not in ROLES:
            raise ValueError(f"unknown learning role: {role}")
        self.path = Path(path)
        self.role = role
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._event_ids = {row.get("event_id") for row in self.rows()
                           if row.get("event_id")}

    def rows(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        rows = []
        for line in self.path.read_text(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("role") == self.role:
                rows.append(row)
        return rows

    def append(self, event: str, *, event_id: str, status: str,
               attempt_id: int | str | None = None, book: int | str | None = None,
               model: str | None = None, reward: float | None = None,
               gain: float | None = None, cost: float | None = None,
               parent: int | str | None = None, request_id: str | None = None,
               patch_id: str | None = None, rollback: str = "not_applicable",
               **details: Any) -> dict[str, Any]:
        if not event or not event_id or not status:
            raise ValueError("event, event_id, and status are required")
        if event_id in self._event_ids:
            return next(row for row in self.rows() if row.get("event_id") == event_id)
        row: dict[str, Any] = {
            "schema": "learning-ledger/1",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "role": self.role, "event": event, "event_id": event_id,
            "status": status, "attempt_id": attempt_id, "book": book,
            "model": model, "reward": reward, "gain": gain, "cost": cost,
            "parent": parent, "request_id": request_id, "patch_id": patch_id,
            "rollback": rollback, **details,
        }
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
        self._event_ids.add(event_id)
        return row
