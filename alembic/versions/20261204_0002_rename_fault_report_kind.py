"""Relabel request kind ``fault_report`` as ``helpdesk``.

The gateway's single AI feature changed from fault-report summarization to IT
help-desk message summarization. Existing rows keep their metadata; only the
kind label changes so history and monitoring stay consistent.

Revision ID: 20261204_0002
Revises: 20261114_0001
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261204_0002"
down_revision: str | None = "20261114_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE request_logs SET kind = 'helpdesk' WHERE kind = 'fault_report'")


def downgrade() -> None:
    op.execute("UPDATE request_logs SET kind = 'fault_report' WHERE kind = 'helpdesk'")
