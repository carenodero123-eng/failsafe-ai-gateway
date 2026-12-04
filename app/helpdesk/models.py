"""Validated structured output for the IT help-desk message summarizer.

The gateway's single AI feature: a staff member writes an IT help-desk
message in plain words, and the gateway returns a fixed, validated set of
fields that a ticketing system can use directly.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Category = Literal[
    "account_access",
    "email",
    "network",
    "hardware",
    "software",
    "printing",
    "other",
]
Priority = Literal["low", "medium", "high", "critical"]
ExtractionMode = Literal["provider", "deterministic"]

CATEGORIES: tuple[str, ...] = (
    "account_access",
    "email",
    "network",
    "hardware",
    "software",
    "printing",
    "other",
)

SUMMARY_FIELDS = (
    "category",
    "priority",
    "affected_system",
    "summary",
    "suggested_action",
)

_PRIORITY_ALIASES = {
    "low": "low",
    "minor": "low",
    "p4": "low",
    "medium": "medium",
    "med": "medium",
    "normal": "medium",
    "moderate": "medium",
    "p3": "medium",
    "high": "high",
    "urgent": "high",
    "major": "high",
    "p2": "high",
    "critical": "critical",
    "crit": "critical",
    "p1": "critical",
}

_CATEGORY_ALIASES = {
    "account": "account_access",
    "access": "account_access",
    "account access": "account_access",
    "account_access": "account_access",
    "login": "account_access",
    "password": "account_access",
    "email": "email",
    "e-mail": "email",
    "mail": "email",
    "network": "network",
    "connectivity": "network",
    "internet": "network",
    "wifi": "network",
    "wi-fi": "network",
    "wi fi": "network",
    "e mail": "email",
    "vpn": "network",
    "hardware": "hardware",
    "device": "hardware",
    "software": "software",
    "application": "software",
    "app": "software",
    "printing": "printing",
    "printer": "printing",
    "print": "printing",
    "other": "other",
}


class HelpdeskSummary(BaseModel):
    """The only shape returned to callers for a summarised help-desk message.

    Missing values stay ``None``. The deterministic extractor and the AI
    prompt both follow this rule instead of inventing plausible values.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: Category | None = None
    priority: Priority | None = None
    affected_system: str | None = Field(default=None, max_length=120)
    summary: str | None = Field(default=None, max_length=300)
    suggested_action: str | None = Field(default=None, max_length=300)

    @field_validator("affected_system", "summary", "suggested_action", mode="before")
    @classmethod
    def _clean_text(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        normalized = " ".join(value.split()).strip().strip("\"'")
        normalized = normalized.rstrip(".;,")
        return normalized or None

    @field_validator("priority", mode="before")
    @classmethod
    def _normalize_priority(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        token = value.strip().lower()
        return _PRIORITY_ALIASES.get(token, token) if token else None

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        token = value.strip().lower().replace("-", " ").replace("_", " ")
        token = " ".join(token.split())
        if not token:
            return None
        return _CATEGORY_ALIASES.get(token, token.replace(" ", "_"))


def missing_fields(summary: HelpdeskSummary) -> tuple[str, ...]:
    """Return the required fields that remain unknown."""

    return tuple(field for field in SUMMARY_FIELDS if getattr(summary, field) is None)


def is_empty_summary(summary: HelpdeskSummary) -> bool:
    """True when no required field carries information."""

    return all(getattr(summary, field) is None for field in SUMMARY_FIELDS)
