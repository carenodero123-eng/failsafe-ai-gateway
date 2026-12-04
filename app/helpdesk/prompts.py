"""Provider-independent prompt for help-desk message summarization."""

from __future__ import annotations

from app.providers.schemas import ChatMessage

SYSTEM_PROMPT = """You turn IT help-desk messages from office staff into ticket fields.
Return exactly one JSON object and nothing else.
The object must contain exactly these keys:
- category: one of "account_access", "email", "network", "hardware",
  "software", "printing", "other", or null
- priority: one of "low", "medium", "high", "critical", or null
- affected_system: the system, device or application affected
  (for example "Outlook", "VPN", "floor 3 printer"), or null
- summary: one short sentence describing the problem, or null
- suggested_action: one short sentence with the first thing IT support
  should do, or null

Rules:
- Base every value on the message. Do not invent names, systems or facts.
- Priority: "critical" when many people or the whole office cannot work,
  "high" when one person cannot work or there is a deadline, "medium" when
  work is slowed, "low" for minor requests. Use null if it cannot be judged.
- Use null for every value you cannot determine.
- Do not include markdown, comments, or explanatory text.
"""


def build_helpdesk_messages(message: str) -> list[ChatMessage]:
    return [
        ChatMessage(role="system", content=SYSTEM_PROMPT),
        ChatMessage(role="user", content=f"Help-desk message:\n{message}"),
    ]
