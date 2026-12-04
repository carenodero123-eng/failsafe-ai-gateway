"""Example help-desk messages for demonstrations, editable from the console.

The defaults are the same everyday IT problems the IT Help Desk application
offers (same names, same words), so both screens tell the same story. Edits
are saved in the console's data folder (``DASHBOARD_DATA_DIR``); on a free hosted instance that folder is
temporary, and the defaults return after a restart.
"""

from __future__ import annotations

import json
from pathlib import Path

from dashboard.testing import data_dir

MAX_EXAMPLES = 40
MAX_NAME = 60
MAX_MESSAGE = 2000

DEFAULT_EXAMPLES: tuple[tuple[str, str], ...] = (
    (
        "Locked out before a deadline",
        "Hi IT, I'm locked out of my account after the password reset and can't "
        "log in. I have a payroll deadline today, please help asap.",
    ),
    (
        "Office Wi-Fi is down",
        "The whole office lost Wi-Fi about ten minutes ago and nobody can reach "
        "the internet or the shared drive.",
    ),
    (
        "Outlook keeps freezing",
        "Outlook keeps freezing for a few seconds whenever I open an attachment. "
        "It's slow but I can still work.",
    ),
    (
        "Printer toner (no rush)",
        "Could someone replace the toner in the floor 3 printer when you get a "
        "chance? No rush.",
    ),
    (
        "VPN keeps dropping",
        "My VPN disconnects every few minutes when I work from home, so I lose "
        "my connection to the finance system.",
    ),
    (
        "Vague message",
        "Hello, just checking in about the thing from last week. Thanks.",
    ),
)


def _path() -> Path:
    return data_dir() / "examples.json"


def load_examples() -> list[dict[str, str]]:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if isinstance(raw, list):
        examples = [
            {"name": str(item["name"])[:MAX_NAME], "message": str(item["message"])[:MAX_MESSAGE]}
            for item in raw
            if isinstance(item, dict) and item.get("name") and item.get("message")
        ]
        if examples:
            return examples[:MAX_EXAMPLES]
    return [{"name": name, "message": message} for name, message in DEFAULT_EXAMPLES]


def save_examples(examples: list[dict[str, str]]) -> None:
    cleaned = []
    seen = set()
    for item in examples:
        name = " ".join(str(item.get("name", "")).split())[:MAX_NAME]
        message = str(item.get("message", "")).strip()[:MAX_MESSAGE]
        if name and len(message) >= 10 and name not in seen:
            cleaned.append({"name": name, "message": message})
            seen.add(name)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cleaned[:MAX_EXAMPLES], indent=2), encoding="utf-8")


def reset_examples() -> None:
    try:
        _path().unlink()
    except FileNotFoundError:
        pass
