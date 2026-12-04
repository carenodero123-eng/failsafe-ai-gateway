"""Structured help-desk answers for the offline simulated provider.

Offline, the gateway has no real model to write ticket JSON. When
``FAKE_PROVIDER_STRUCTURED_OUTPUT`` is enabled, the offline provider answers a
help-desk prompt with the JSON a well-behaved model would return, built from
the message by the same rules the deterministic fallback uses. Demos then show
the normal AI path ("extraction: provider"), and the rule-based fallback
appears only when an AI answer is actually unusable, as with a live model.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from app.helpdesk.extraction import extract_helpdesk_summary
from app.helpdesk.prompts import SYSTEM_PROMPT
from app.providers.schemas import ChatMessage

_USER_PREFIX = "Help-desk message:\n"


def simulated_helpdesk_reply(messages: Sequence[ChatMessage]) -> str | None:
    """Return ticket JSON for a help-desk prompt, ``None`` for anything else."""

    first = messages[0] if messages else None
    if first is None or first.role != "system" or first.content != SYSTEM_PROMPT.strip():
        return None
    user = [message.content for message in messages if message.role == "user"]
    if not user or not user[-1].startswith(_USER_PREFIX):
        return None
    summary = extract_helpdesk_summary(user[-1].removeprefix(_USER_PREFIX))
    return json.dumps(summary.model_dump(mode="json"))
