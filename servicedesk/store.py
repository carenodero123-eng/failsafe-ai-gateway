"""The IT Help Desk's own ticket database (SQLite).

Tickets are the application's business data, so the application stores them,
including the staff member's own message. The gateway, by contrast, never
stores message text: it only keeps operational metadata. That split is part of
why the gateway is middleware and this is the application.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from servicedesk.gateway import TicketFields

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PRIORITIES = ("critical", "high", "medium", "low")
CATEGORIES = ("account_access", "email", "network", "hardware", "software", "printing", "other")
STATUSES = ("open", "closed")
NOT_SUMMARISED = "not_summarised"
EDITABLE = ("category", "priority", "affected_system", "summary", "suggested_action", "notes", "status")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at        TEXT NOT NULL,
    requester         TEXT,
    location          TEXT,
    message           TEXT NOT NULL,
    category          TEXT,
    priority          TEXT,
    affected_system   TEXT,
    summary           TEXT,
    suggested_action  TEXT,
    extraction        TEXT NOT NULL,
    extraction_reason TEXT,
    provider          TEXT,
    providers_tried   TEXT,
    missing_fields    TEXT,
    gateway_request   TEXT,
    latency_ms        REAL,
    cost_usd          REAL,
    notes             TEXT,
    status            TEXT NOT NULL DEFAULT 'open'
)
"""


def default_path() -> Path:
    override = os.environ.get("SERVICEDESK_DB", "").strip()
    return Path(override) if override else PROJECT_ROOT / "data" / "servicedesk.db"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _field_values(result: TicketFields | None) -> dict[str, object]:
    if result is None:
        return {
            "category": None,
            "priority": None,
            "affected_system": None,
            "summary": None,
            "suggested_action": None,
            "extraction": NOT_SUMMARISED,
            "extraction_reason": "gateway_unreachable",
            "provider": None,
            "providers_tried": "",
            "missing_fields": "",
            "gateway_request": None,
            "latency_ms": None,
            "cost_usd": None,
        }
    fields = result.fields
    return {
        "category": fields.get("category"),
        "priority": fields.get("priority"),
        "affected_system": fields.get("affected_system"),
        "summary": fields.get("summary"),
        "suggested_action": fields.get("suggested_action"),
        "extraction": result.extraction,
        "extraction_reason": result.extraction_reason,
        "provider": result.provider,
        "providers_tried": ", ".join(result.providers_tried),
        "missing_fields": json.dumps(result.missing_fields),
        "gateway_request": result.request_id,
        "latency_ms": round(result.latency_ms, 1),
        "cost_usd": result.cost_usd,
    }


class TicketStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def add(
        self,
        message: str,
        result: TicketFields | None,
        *,
        requester: str | None = None,
        location: str | None = None,
    ) -> int:
        values = {
            "created_at": _now(),
            "requester": (requester or "").strip() or None,
            "location": (location or "").strip() or None,
            "message": message.strip(),
            **_field_values(result),
        }
        columns = ", ".join(values)
        marks = ", ".join(f":{name}" for name in values)
        with self._connect() as connection:
            cursor = connection.execute(
                f"INSERT INTO tickets ({columns}) VALUES ({marks})",  # noqa: S608 - fixed names
                values,
            )
            return int(cursor.lastrowid)

    def resummarise(self, ticket_id: int, result: TicketFields) -> None:
        values = _field_values(result)
        assignments = ", ".join(f"{name} = :{name}" for name in values)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE tickets SET {assignments} WHERE id = :id",  # noqa: S608 - fixed names
                {**values, "id": ticket_id},
            )

    def update(self, ticket_id: int, changes: dict[str, object]) -> None:
        """Edit a ticket's working fields (support staff corrections)."""

        unknown = set(changes) - set(EDITABLE)
        if unknown:
            raise ValueError(f"fields cannot be edited: {sorted(unknown)}")
        if "status" in changes and changes["status"] not in STATUSES:
            raise ValueError("unknown ticket status")
        if changes.get("priority") not in (None, *PRIORITIES):
            raise ValueError("unknown priority")
        if changes.get("category") not in (None, *CATEGORIES):
            raise ValueError("unknown category")
        if not changes:
            return
        assignments = ", ".join(f"{name} = :{name}" for name in changes)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE tickets SET {assignments} WHERE id = :id",  # noqa: S608 - whitelisted names
                {**changes, "id": ticket_id},
            )

    def set_status(self, ticket_id: int, status: str) -> None:
        self.update(ticket_id, {"status": status})

    def delete(self, ticket_id: int) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM tickets WHERE id = ?", (ticket_id,))

    def get(self, ticket_id: int) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return dict(row) if row else None

    def list(
        self,
        *,
        status: str | None = None,
        priority: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, object]]:
        clauses, params = [], []
        for column, value in (("status", status), ("priority", priority), ("category", category)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM tickets {where} ORDER BY id DESC",  # noqa: S608 - fixed clauses
                params,
            ).fetchall()
        return [dict(row) for row in rows]
