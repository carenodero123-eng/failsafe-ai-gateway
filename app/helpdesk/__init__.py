"""Provider-independent IT help-desk message summarization (the AI feature)."""

from app.helpdesk.extraction import extract_helpdesk_summary
from app.helpdesk.factory import build_helpdesk_service
from app.helpdesk.models import (
    CATEGORIES,
    SUMMARY_FIELDS,
    Category,
    HelpdeskSummary,
    Priority,
    is_empty_summary,
    missing_fields,
)
from app.helpdesk.parsing import HelpdeskSummaryParseError, parse_helpdesk_summary
from app.helpdesk.service import HelpdeskService, HelpdeskSummaryResult

__all__ = [
    "CATEGORIES",
    "Category",
    "HelpdeskService",
    "HelpdeskSummary",
    "HelpdeskSummaryParseError",
    "HelpdeskSummaryResult",
    "Priority",
    "SUMMARY_FIELDS",
    "build_helpdesk_service",
    "extract_helpdesk_summary",
    "is_empty_summary",
    "missing_fields",
    "parse_helpdesk_summary",
]
