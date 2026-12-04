"""Parse and validate AI-produced help-desk summaries."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import ValidationError

from app.helpdesk.models import HelpdeskSummary

ParseFailureReason = Literal["ai_invalid_json", "ai_invalid_schema"]


class HelpdeskSummaryParseError(Exception):
    """AI output could not be decoded into the validated summary contract."""

    def __init__(self, reason: ParseFailureReason) -> None:
        super().__init__(reason)
        self.reason = reason


def parse_helpdesk_summary(content: str) -> HelpdeskSummary:
    """Decode strict JSON from a provider response and validate it.

    Models occasionally wrap JSON in markdown fences or add prose. The parser
    locates the first complete object; schema validation remains strict and
    unknown keys are rejected.
    """

    text = content.strip()
    if not text:
        raise HelpdeskSummaryParseError("ai_invalid_json")

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise HelpdeskSummaryParseError("ai_invalid_json")

    try:
        payload = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError) as error:
        raise HelpdeskSummaryParseError("ai_invalid_json") from error

    if not isinstance(payload, dict):
        raise HelpdeskSummaryParseError("ai_invalid_json")

    try:
        return HelpdeskSummary.model_validate(payload)
    except ValidationError as error:
        raise HelpdeskSummaryParseError("ai_invalid_schema") from error
