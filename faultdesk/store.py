"""The IT Fault Desk's own ticket database (SQLite).

Tickets are the application's business data, so the application stores them,
including the reporter's own description. The gateway, by contrast, never
stores report text: it only keeps operational metadata. That split is part of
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

from faultdesk.gateway import StructuredReport

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEVERITIES = ("critical", "high", "medium", "low")
STATUSES = ("open", "closed")
NOT_STRUCTURED = "not_structured"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at        TEXT NOT NULL,
    reporter          TEXT,
    location          TEXT,
    description       TEXT NOT NULL,
    machine           TEXT,
    fault_description TEXT,
    temperature       REAL,
    temperature_unit  TEXT,
    downtime          TEXT,
    action_taken      TEXT,
    severity          TEXT,
    extraction        TEXT NOT NULL,
    extraction_reason TEXT,
    provider          TEXT,
    providers_tried   TEXT,
    missing_fields    TEXT,
    gateway_request   TEXT,
    latency_ms        REAL,
    cost_usd          REAL,
    status            TEXT NOT NULL DEFAULT 'open'
)
"""


def default_path() -> Path:
    override = os.environ.get("FAULTDESK_DB", "").strip()
    return Path(override) if override else PROJECT_ROOT / "data" / "faultdesk.db"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _structured_values(result: StructuredReport | None) -> dict[str, object]:
    if result is None:
        return {
            "machine": None,
            "fault_description": None,
            "temperature": None,
            "temperature_unit": None,
            "downtime": None,
            "action_taken": None,
            "severity": None,
            "extraction": NOT_STRUCTURED,
            "extraction_reason": "gateway_unreachable",
            "provider": None,
            "providers_tried": "",
            "missing_fields": "",
            "gateway_request": None,
            "latency_ms": None,
            "cost_usd": None,
        }
    summary = result.summary
    temperature = summary.get("temperature")
    return {
        "machine": summary.get("machine"),
        "fault_description": summary.get("fault_description"),
        "temperature": float(temperature) if isinstance(temperature, (int, float)) else None,
        "temperature_unit": summary.get("temperature_unit"),
        "downtime": summary.get("downtime"),
        "action_taken": summary.get("action_taken"),
        "severity": summary.get("severity"),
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
        description: str,
        result: StructuredReport | None,
        *,
        reporter: str | None = None,
        location: str | None = None,
    ) -> int:
        values = {
            "created_at": _now(),
            "reporter": (reporter or "").strip() or None,
            "location": (location or "").strip() or None,
            "description": description.strip(),
            **_structured_values(result),
        }
        columns = ", ".join(values)
        marks = ", ".join(f":{name}" for name in values)
        with self._connect() as connection:
            cursor = connection.execute(
                f"INSERT INTO tickets ({columns}) VALUES ({marks})",  # noqa: S608 - fixed names
                values,
            )
            return int(cursor.lastrowid)

    def restructure(self, ticket_id: int, result: StructuredReport) -> None:
        values = _structured_values(result)
        assignments = ", ".join(f"{name} = :{name}" for name in values)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE tickets SET {assignments} WHERE id = :id",  # noqa: S608 - fixed names
                {**values, "id": ticket_id},
            )

    def set_status(self, ticket_id: int, status: str) -> None:
        if status not in STATUSES:
            raise ValueError("unknown ticket status")
        with self._connect() as connection:
            connection.execute("UPDATE tickets SET status = ? WHERE id = ?", (status, ticket_id))

    def get(self, ticket_id: int) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return dict(row) if row else None

    def list(
        self, *, status: str | None = None, severity: str | None = None
    ) -> list[dict[str, object]]:
        clauses, params = [], []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM tickets {where} ORDER BY id DESC",  # noqa: S608 - fixed clauses
                params,
            ).fetchall()
        return [dict(row) for row in rows]
