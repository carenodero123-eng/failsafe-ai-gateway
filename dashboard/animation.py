"""Animated diagrams for the console, built from real gateway responses.

:func:`route_stages` turns one response from the gateway (its status code and
JSON body) into the stages the request went through: the gate checks, model
approval, each provider tried, the answer check and the reply. The HTML
helpers draw those stages, or the overall architecture, as small animated
pictures. Every value placed in the HTML is escaped; nothing comes from user
input unescaped.
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from dataclasses import dataclass

PROVIDER_NAMES = {
    "openai": "Groq (live AI)",
    "fake": "Simulated AI",
    "faults": "Fault simulator",
}

REASONS = {
    "provider_timeout": "did not answer in time",
    "provider_rate_limit": "said 'too many requests' (429)",
    "provider_server_error": "had a server error (500)",
    "provider_unavailable": "could not be reached",
    "provider_circuit_open": "skipped: circuit breaker open",
    "provider_authentication_failed": "rejected the API key (401)",
    "provider_invalid_response": "sent an unusable reply",
    "ai_invalid_json": "answer was not valid ticket JSON",
    "ai_invalid_schema": "answer had wrong or extra fields",
    "ai_empty_summary": "answer was empty",
}

_GATE_ERRORS = {
    "authentication_required": "no valid API key",
    "permission_denied": "key not allowed here",
    "rate_limit_exceeded": "rate limit reached (429)",
    "budget_exceeded": "budget limit reached",
}
_MODEL_ERRORS = {
    "model_retired": "model is retired",
    "model_not_approved": "model is not on the approved list",
    "provider_invalid_request": "model not offered by this provider",
    "provider_not_found": "provider does not exist",
}

TONE_COLORS = {
    "ok": ("#166534", "#F0FDF4"),
    "warn": ("#92400E", "#FFFBEB"),
    "bad": ("#991B1B", "#FEF2F2"),
    "info": ("#1E3A8A", "#EFF6FF"),
    "skip": ("#6B7280", "#F9FAFB"),
}


@dataclass(frozen=True)
class Stage:
    title: str
    detail: str
    tone: str


def provider_label(name: object) -> str:
    text = str(name or "")
    return PROVIDER_NAMES.get(text, text or "none")


def _reason(code: object) -> str:
    text = str(code or "")
    return REASONS.get(text, text.replace("_", " ") or "failed")


def route_stages(kind: str, status_code: int, body: object) -> list[Stage]:
    """The stages one request went through, read from the gateway's reply."""

    payload = body if isinstance(body, dict) else {}
    error = payload.get("error") if isinstance(payload.get("error"), dict) else None
    code = str(error.get("code")) if error else ""
    endpoint = "/helpdesk/summarize" if kind == "helpdesk" else "/generate"
    stages = [Stage("Application", f"sends POST {endpoint}", "info")]

    if code in _GATE_ERRORS:
        stages.append(Stage("Gate checks", _GATE_ERRORS[code], "bad"))
        stages.append(Stage("Reply", f"refused, HTTP {status_code}", "bad"))
        return stages
    stages.append(Stage("Gate checks", "key, rate limit and budget OK", "ok"))

    if code in _MODEL_ERRORS:
        stages.append(Stage("Model approval", _MODEL_ERRORS[code], "bad"))
        stages.append(Stage("Reply", f"refused, HTTP {status_code}", "bad"))
        return stages
    selected = payload.get("selected_provider") or payload.get("requested_provider")
    stages.append(Stage("Model approval", f"{provider_label(selected)}: approved", "ok"))

    tried = [str(p) for p in payload.get("providers_tried") or []]
    retries = int(payload.get("retry_count") or 0)
    answered_by = payload.get("provider")
    if error and not tried:
        stages.append(Stage("Providers", f"all failed: {_reason(code)}", "bad"))
        stages.append(Stage("Reply", f"error returned, HTTP {status_code}", "bad"))
        return stages
    for index, name in enumerate(tried):
        last = index == len(tried) - 1
        prefix = "Provider" if index == 0 else "Backup"
        retry_note = f" after {retries} retr{'y' if retries == 1 else 'ies'}" if index == 0 and retries else ""
        if last and answered_by == name:
            stages.append(Stage(f"{prefix}: {provider_label(name)}", f"answered{retry_note}", "ok"))
        else:
            reason = payload.get("fallback_reason") if not last else payload.get("extraction_reason")
            stages.append(
                Stage(f"{prefix}: {provider_label(name)}", f"{_reason(reason)}{retry_note}", "bad")
            )

    if kind == "helpdesk" and status_code == 200:
        extraction = payload.get("extraction")
        if extraction == "provider":
            stages.append(Stage("Answer check", "valid ticket JSON: used as is", "ok"))
        elif answered_by:
            stages.append(
                Stage(
                    "Answer check",
                    f"{_reason(payload.get('extraction_reason'))}: rules filled the ticket",
                    "warn",
                )
            )
        else:
            stages.append(Stage("Rule-based extractor", "no provider answered: rules filled the ticket", "warn"))
        missing = payload.get("missing_fields") or []
        detail = f"ticket returned ({len(missing)} field(s) left empty)" if missing else "ticket returned"
        stages.append(Stage("Reply", detail, "ok"))
    elif status_code == 200:
        stages.append(Stage("Reply", "answer returned", "ok"))
    else:
        stages.append(Stage("Reply", f"error returned: {_reason(code)} (HTTP {status_code})", "bad"))
    return stages


def route_html(stages: Sequence[Stage], *, step_seconds: float = 0.55) -> str:
    """Stages appear one after another, joined by arrows with a moving dot."""

    parts = []
    for index, stage in enumerate(stages):
        color, background = TONE_COLORS.get(stage.tone, TONE_COLORS["info"])
        delay = index * step_seconds
        if index:
            parts.append(
                f'<div class="link" style="animation-delay:{delay - step_seconds / 2:.2f}s">'
                f'<span class="dot" style="animation-delay:{delay - step_seconds / 2:.2f}s"></span></div>'
            )
        parts.append(
            f'<div class="stage" style="border-color:{color};background:{background};'
            f'animation-delay:{delay:.2f}s">'
            f'<div class="title" style="color:{color}">{html.escape(stage.title)}</div>'
            f'<div class="detail">{html.escape(stage.detail)}</div></div>'
        )
    return _ROUTE_TEMPLATE.replace("__STAGES__", "".join(parts))


_ROUTE_TEMPLATE = """<!DOCTYPE html><html><head><style>
body { margin: 0; font-family: "Source Sans Pro", system-ui, sans-serif; background: transparent; }
.route { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 0; padding: 6px 2px; }
.stage { width: 150px; min-height: 74px; border: 2px solid; border-radius: 10px;
         padding: 8px 10px; box-sizing: border-box; opacity: 0;
         animation: show .45s ease-out forwards; }
.title { font-weight: 700; font-size: 13px; margin-bottom: 3px; }
.detail { color: #374151; font-size: 12.5px; line-height: 1.3; }
.link { position: relative; width: 34px; height: 2px; background: #D1D5DB; opacity: 0;
        animation: show .3s ease-out forwards; }
.dot { position: absolute; top: -3px; left: 0; width: 8px; height: 8px; border-radius: 50%;
       background: #0F766E; animation: travel .5s ease-in-out forwards; }
@keyframes show { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
@keyframes travel { from { left: 0; } to { left: 26px; } }
</style></head><body><div class="route">__STAGES__</div></body></html>"""


def architecture_html(default_provider: str | None = None, providers: Sequence[str] = ()) -> str:
    """Applications -> gateway -> providers, with requests flowing through."""

    shown = [p for p in ("openai", "fake", "faults") if not providers or p in providers]
    rows = []
    for index, name in enumerate(shown):
        y = 40 + index * 78
        active = name == default_provider
        stroke = "#0F766E" if active else "#9CA3AF"
        label = html.escape(provider_label(name))
        badge = (
            f'<text x="740" y="{y + 50}" font-size="11" fill="#0F766E" font-weight="700">default</text>'
            if active
            else ""
        )
        rows.append(
            f'<path id="out{index}" d="M 545 150 C 600 150, 600 {y + 28}, 660 {y + 28}" '
            f'stroke="{stroke}" stroke-width="{2.5 if active else 1.5}" fill="none"/>'
            f'<rect x="660" y="{y}" width="190" height="56" rx="10" fill="#FFFFFF" '
            f'stroke="{stroke}" stroke-width="{2.5 if active else 1.5}"/>'
            f'<text x="755" y="{y + 33}" text-anchor="middle" font-size="14" '
            f'font-weight="{700 if active else 500}" fill="#1F2937">{label}</text>{badge}'
        )
        if active:
            rows.append(
                f'<circle r="5" fill="#0F766E"><animateMotion dur="2.4s" begin="1.2s" '
                f'repeatCount="indefinite"><mpath href="#out{index}"/></animateMotion></circle>'
            )
    return _ARCH_TEMPLATE.replace("__PROVIDERS__", "".join(rows))


_ARCH_TEMPLATE = """<!DOCTYPE html><html><head><style>
body { margin: 0; font-family: "Source Sans Pro", system-ui, sans-serif; }
</style></head><body>
<svg viewBox="0 0 870 300" width="100%" role="img"
     aria-label="Applications send requests to the gateway, which forwards them to an AI provider">
  <text x="95" y="22" text-anchor="middle" font-size="12" fill="#6B7280">APPLICATIONS</text>
  <text x="430" y="22" text-anchor="middle" font-size="12" fill="#0F766E" font-weight="700">FAILSAFE AI GATEWAY</text>
  <text x="755" y="22" text-anchor="middle" font-size="12" fill="#6B7280">AI PROVIDERS</text>
  <rect x="10" y="70" width="170" height="56" rx="10" fill="#FFFFFF" stroke="#9CA3AF"/>
  <text x="95" y="103" text-anchor="middle" font-size="14" fill="#1F2937">An application</text>
  <rect x="10" y="160" width="170" height="56" rx="10" fill="#FFFFFF" stroke="#D1D5DB" stroke-dasharray="4 3"/>
  <text x="95" y="193" text-anchor="middle" font-size="14" fill="#6B7280">Another application</text>
  <path id="in0" d="M 180 98 C 230 98, 240 150, 315 150" stroke="#9CA3AF" stroke-width="1.5" fill="none"/>
  <path id="in1" d="M 180 188 C 230 188, 240 150, 315 150" stroke="#D1D5DB" stroke-width="1.5" fill="none"/>
  <rect x="315" y="40" width="230" height="230" rx="14" fill="#F0FDFA" stroke="#0F766E" stroke-width="2"/>
  <g font-size="13" fill="#134E4A">
    <rect x="332" y="58" width="196" height="34" rx="7" fill="#FFFFFF" stroke="#99F6E4"/>
    <text x="430" y="80" text-anchor="middle">1  Key, rate limit, budget</text>
    <rect x="332" y="100" width="196" height="34" rx="7" fill="#FFFFFF" stroke="#99F6E4"/>
    <text x="430" y="122" text-anchor="middle">2  Approved model?</text>
    <rect x="332" y="142" width="196" height="34" rx="7" fill="#FFFFFF" stroke="#99F6E4"/>
    <text x="430" y="164" text-anchor="middle">3  Timeout, retry, circuit</text>
    <rect x="332" y="184" width="196" height="34" rx="7" fill="#FFFFFF" stroke="#99F6E4"/>
    <text x="430" y="206" text-anchor="middle">4  Backup provider, fallback</text>
    <rect x="332" y="226" width="196" height="34" rx="7" fill="#FFFFFF" stroke="#99F6E4"/>
    <text x="430" y="248" text-anchor="middle">5  Check answer, log metadata</text>
  </g>
  <circle r="5" fill="#0F766E"><animateMotion dur="2.4s" repeatCount="indefinite"><mpath href="#in0"/></animateMotion></circle>
  __PROVIDERS__
</svg></body></html>"""
