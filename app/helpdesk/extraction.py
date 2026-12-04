"""Deterministic rule-based extraction for the help-desk fallback path.

Used when the AI provider fails or its answer is unusable. Every value comes
from a fixed rule applied to the message itself:

* ``category`` and ``priority`` from keyword rules (or explicit labels such as
  ``Priority: high``),
* ``affected_system`` from a list of known systems named in the message,
* ``summary`` from the message's first sentence,
* ``suggested_action`` from a fixed playbook step for the category.

Anything the rules cannot determine remains ``None``; nothing is guessed.
"""

from __future__ import annotations

import re

from app.helpdesk.models import HelpdeskSummary

_UNKNOWN_VALUES = {"", "-", "n/a", "na", "none", "null", "unknown", "tbd", "not sure"}

_LABEL_LINE = re.compile(r"(?im)^\s*([A-Za-z][A-Za-z /_-]{0,30}?)\s*:\s*(.+?)\s*$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")

_LABELS = {
    "category": "category",
    "type": "category",
    "priority": "priority",
    "urgency": "priority",
    "system": "affected_system",
    "affected system": "affected_system",
    "application": "affected_system",
    "device": "affected_system",
    "summary": "summary",
    "problem": "summary",
    "issue": "summary",
    "action": "suggested_action",
    "suggested action": "suggested_action",
    "next step": "suggested_action",
}

# Category keywords, checked on whole words. Ties go to the earlier category.
_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "account_access": (
        "password", "log in", "login", "log on", "sign in", "signin", "locked out",
        "account", "access denied", "permission", "mfa", "2fa", "authenticator",
    ),
    "email": ("email", "e-mail", "outlook", "inbox", "mailbox", "mail"),
    "printing": ("printer", "printing", "print", "toner", "paper jam", "jamming", "scanner"),
    "network": (
        "wifi", "wi-fi", "internet", "network", "vpn", "connection", "disconnect",
        "disconnects", "ethernet",
    ),
    "hardware": (
        "laptop", "computer", "pc", "monitor", "screen", "keyboard", "mouse",
        "battery", "charger", "headset", "dock", "docking station",
    ),
    "software": (
        "install", "installed", "update", "crash", "crashes", "freezes", "error message",
        "excel", "word", "teams", "software", "application", "licence", "license",
    ),
}

# Checked in order: the first matching level wins.
_PRIORITY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "critical",
        (
            "whole office", "everyone", "all staff", "entire office", "company-wide",
            "nobody can", "no one can", "outage", "whole team", "all users",
        ),
    ),
    (
        "high",
        (
            "urgent", "asap", "can't work", "cannot work", "unable to work",
            "deadline", "immediately", "blocked", "locked out", "can't log in",
            "cannot log in",
        ),
    ),
    ("low", ("no rush", "when you can", "when you get a chance", "not urgent", "minor", "low priority")),
    ("medium", ("slow", "intermittent", "sometimes", "keeps", "occasionally", "every now and then")),
)

# Known systems, most specific first; the first one named in the message wins.
_SYSTEMS: tuple[tuple[str, str], ...] = (
    ("outlook", "Outlook"),
    ("microsoft teams", "Microsoft Teams"),
    ("teams", "Microsoft Teams"),
    ("sharepoint", "SharePoint"),
    ("onedrive", "OneDrive"),
    ("excel", "Excel"),
    ("zoom", "Zoom"),
    ("vpn", "VPN"),
    ("wi-fi", "Wi-Fi"),
    ("wifi", "Wi-Fi"),
    ("payroll", "Payroll system"),
    ("printer", "Printer"),
    ("laptop", "Laptop"),
    ("monitor", "Monitor"),
    ("docking station", "Docking station"),
    ("email", "Email"),
)

_PLAYBOOK = {
    "account_access": "Verify the user's identity, then reset the password or unlock the account",
    "email": "Check the mailbox status and the user's email client connection",
    "network": "Check the user's network and VPN connection, then the local access point",
    "hardware": "Inspect the device and repair or replace the faulty part",
    "software": "Reproduce the error, then update or reinstall the application",
    "printing": "Check the print queue, paper and toner, then restart the printer",
}


def _contains(text: str, phrase: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None


def _clean(value: str) -> str | None:
    cleaned = " ".join(value.split()).strip().strip("\"'").rstrip(".;,")
    return None if cleaned.lower() in _UNKNOWN_VALUES else cleaned


def _labels(message: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for label, value in _LABEL_LINE.findall(message):
        field = _LABELS.get(" ".join(label.lower().replace("_", " ").split()))
        cleaned = _clean(value)
        if field and cleaned and field not in found:
            found[field] = cleaned
    return found


def _category(text: str) -> str | None:
    best, best_hits = None, 0
    for category, keywords in _CATEGORY_KEYWORDS.items():
        hits = sum(1 for keyword in keywords if _contains(text, keyword))
        if hits > best_hits:
            best, best_hits = category, hits
    return best


def _priority(text: str) -> str | None:
    for level, phrases in _PRIORITY_RULES:
        if any(_contains(text, phrase) for phrase in phrases):
            return level
    return None


def _system(text: str) -> str | None:
    positions = [
        (match.start(), name)
        for phrase, name in _SYSTEMS
        if (match := re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text))
    ]
    return min(positions)[1] if positions else None


def _first_sentence(message: str) -> str | None:
    for part in _SENTENCE_SPLIT.split(message):
        if _LABEL_LINE.match(part):
            continue
        cleaned = _clean(part)
        if cleaned and len(cleaned) >= 8:
            return cleaned[:200]
    return None


def extract_helpdesk_summary(message: str) -> HelpdeskSummary:
    """Apply the fixed rules to one message; unknown fields stay ``None``."""

    labelled = _labels(message)
    text = message.lower()

    category = labelled.get("category")
    try:
        draft = HelpdeskSummary(category=category) if category else None
    except ValueError:
        draft = None
    category = draft.category if draft else _category(text)

    priority = labelled.get("priority")
    try:
        priority = HelpdeskSummary(priority=priority).priority if priority else _priority(text)
    except ValueError:
        priority = _priority(text)

    return HelpdeskSummary(
        category=category,
        priority=priority,
        affected_system=labelled.get("affected_system") or _system(text),
        summary=labelled.get("summary") or _first_sentence(message),
        suggested_action=labelled.get("suggested_action") or _PLAYBOOK.get(category or ""),
    )
