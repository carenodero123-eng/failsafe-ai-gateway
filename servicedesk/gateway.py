"""How the IT Help Desk talks to the FailSafe AI Gateway.

This is the only place the application touches AI, and it never talks to an
AI company directly: it sends the staff member's message to the gateway over
HTTP and receives fixed, validated ticket fields back. Timeouts, retries,
budget, fallback and logging all happen inside the gateway, so this file stays
small.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

from servicedesk import __version__

SUMMARIZE_PATH = "/api/v1/helpdesk/summarize"


def with_default_scheme(value: str) -> str:
    """Turn a bare host such as ``api.onrender.com`` into an HTTPS URL.

    Render passes one service another's public host name without a scheme.
    """

    raw = value.strip()
    if raw and "://" not in raw:
        return f"https://{raw}"
    return raw
TICKET_FIELDS = ("category", "priority", "affected_system", "summary", "suggested_action")


@dataclass(frozen=True)
class TicketFields:
    """What the gateway returned for one help-desk message."""

    fields: dict[str, object]
    extraction: str
    extraction_reason: str | None
    provider: str | None
    providers_tried: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    request_id: str = ""
    latency_ms: float = 0.0
    cost_usd: float = 0.0

    @property
    def used_ai(self) -> bool:
        return self.extraction == "provider"


class GatewayError(Exception):
    """The gateway refused the request or could not be reached."""

    def __init__(self, code: str, message: str, *, unreachable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.unreachable = unreachable


class GatewayClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        *,
        api_key: str | None = None,
        timeout_seconds: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        headers = {"User-Agent": f"it-help-desk/{__version__}"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(
            timeout=timeout_seconds,
            headers=headers,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    def __enter__(self) -> GatewayClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def is_ready(self) -> bool:
        try:
            response = self._client.get(f"{self._base_url}/health/ready", timeout=5.0)
        except httpx.HTTPError:
            return False
        try:
            return response.status_code == 200 and response.json().get("status") == "ready"
        except ValueError:
            return False

    def summarize(self, message: str, *, provider: str | None = None) -> TicketFields:
        """Turn a free-text help-desk message into ticket fields via the gateway."""

        body: dict[str, object] = {"message": message}
        if provider:
            body["provider"] = provider
        started = time.perf_counter()
        try:
            response = self._client.post(f"{self._base_url}{SUMMARIZE_PATH}", json=body)
        except httpx.TimeoutException:
            raise GatewayError(
                "gateway_timeout", "The AI gateway did not answer in time.", unreachable=True
            ) from None
        except httpx.HTTPError:
            raise GatewayError(
                "gateway_unreachable", "The AI gateway could not be reached.", unreachable=True
            ) from None
        latency_ms = (time.perf_counter() - started) * 1000
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code != 200 or not isinstance(payload, dict):
            error = payload.get("error") if isinstance(payload, dict) else None
            error = error if isinstance(error, dict) else {}
            raise GatewayError(
                str(error.get("code") or f"http_{response.status_code}"),
                str(error.get("message") or f"The gateway returned HTTP {response.status_code}."),
            )
        summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
        return TicketFields(
            fields={name: summary.get(name) for name in TICKET_FIELDS},
            extraction=str(payload.get("extraction") or "unknown"),
            extraction_reason=payload.get("extraction_reason"),
            provider=payload.get("provider"),
            providers_tried=list(payload.get("providers_tried") or []),
            missing_fields=list(payload.get("missing_fields") or []),
            request_id=str(payload.get("request_id") or ""),
            latency_ms=latency_ms,
            cost_usd=float(payload.get("cost_usd") or 0.0),
        )
