"""Shared look and session plumbing for every console page.

Pages call :func:`api_client` for an HTTP client built from the sidebar
connection settings, and :func:`require_api` to stop with a clear message when
the API is not running. All HTML written here is either static or escaped with
:func:`html.escape`, so text that comes from the API cannot inject markup.
"""

from __future__ import annotations

import html
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

import streamlit as st

from dashboard.client import ApiClient, DashboardApiError
from dashboard.config import DashboardSettings
from dashboard.models import HealthStatus, ReadinessStatus

SETTINGS_KEY = "_dashboard_settings"
STATUS_KEY = "_dashboard_status"
GITHUB_URL = "https://github.com/carenodero123-eng/failsafe-ai-gateway"

# A calm palette: one accent, and three status colours used only for status.
INK = "#1F2937"
MUTED = "#6B7280"
LINE = "#E5E7EB"
ACCENT = "#0F766E"
TONES = {
    "ok": ("#166534", "#DCFCE7"),
    "warn": ("#92400E", "#FEF3C7"),
    "bad": ("#991B1B", "#FEE2E2"),
    "info": ("#1E3A8A", "#DBEAFE"),
    "plain": ("#374151", "#F3F4F6"),
}

# Request outcomes in plain words. "degraded" in the API means the answer was
# produced by a backup path (another provider, or the rule-based extractor).
STATUS_WORDS = {
    "success": "OK",
    "degraded": "OK via backup",
    "error": "Refused / failed",
}
STATUS_HELP = (
    "OK: answered normally. OK via backup: the answer came from a backup path "
    "(another provider, or the rule-based extractor because the AI answer was "
    "unusable). Refused / failed: the gateway refused the request (for example "
    "no key, rate limit, retired model) or every provider failed."
)

_CSS = f"""
<style>
.block-container {{ padding-top: 1.4rem; max-width: 1280px; }}
h1, h2, h3 {{ color: {INK}; letter-spacing: -0.01em; }}
.lead {{ color: {MUTED}; font-size: 1.02rem; margin: -0.4rem 0 1.2rem; max-width: 860px; }}
div[data-testid="stMetric"] {{ background: #FFFFFF; border: 1px solid {LINE};
        border-radius: 10px; padding: 12px 16px; }}
div[data-testid="stMetricLabel"] p {{ color: {MUTED}; font-weight: 600; }}
.tag {{ display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: .8rem;
        font-weight: 600; margin: 0 6px 4px 0; }}
.ticket {{ border: 1px solid {LINE}; border-radius: 12px; padding: 14px 18px; background: #FFFFFF; }}
.ticket .row {{ display: flex; gap: 12px; padding: 6px 0; border-bottom: 1px solid #F3F4F6; }}
.ticket .row:last-child {{ border-bottom: 0; }}
.ticket .key {{ width: 150px; color: {MUTED}; font-size: .86rem; flex-shrink: 0; }}
.ticket .val {{ color: {INK}; font-weight: 600; }}
.ticket .empty {{ color: #9CA3AF; font-weight: 400; font-style: italic; }}
.facts {{ color: {MUTED}; font-size: .88rem; margin-top: 6px; }}
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def page_header(title: str, lead: str = "") -> None:
    st.title(title)
    if lead:
        st.markdown(f'<p class="lead">{html.escape(lead)}</p>', unsafe_allow_html=True)


def tag(text: str, tone: str = "plain") -> str:
    color, background = TONES.get(tone, TONES["plain"])
    return (
        f'<span class="tag" style="color:{color};background:{background}">'
        f"{html.escape(text)}</span>"
    )


def tags(items: Sequence[tuple[str, str]]) -> None:
    st.markdown("".join(tag(text, tone) for text, tone in items), unsafe_allow_html=True)


TICKET_FIELDS = (
    ("category", "Category"),
    ("priority", "Priority"),
    ("affected_system", "Affected system"),
    ("summary", "Summary"),
    ("suggested_action", "Suggested first action"),
)


def ticket(summary: dict[str, object]) -> None:
    """The five fixed fields of a help-desk ticket; empty ones say so."""

    rows = []
    for key, label in TICKET_FIELDS:
        value = summary.get(key)
        shown = (
            f'<span class="val">{html.escape(str(value).replace("_", " "))}</span>'
            if value not in (None, "")
            else '<span class="empty">not stated in the message (left empty)</span>'
        )
        rows.append(f'<div class="row"><div class="key">{label}</div>{shown}</div>')
    st.markdown(f'<div class="ticket">{"".join(rows)}</div>', unsafe_allow_html=True)


def facts(items: Sequence[str]) -> None:
    st.markdown(
        f'<div class="facts">{html.escape("  ·  ".join(i for i in items if i))}</div>',
        unsafe_allow_html=True,
    )


# --------------------------------------------------------------------------
# Session: connection settings and API status
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ApiStatus:
    live: HealthStatus | None
    ready: ReadinessStatus | None
    error: DashboardApiError | None

    @property
    def reachable(self) -> bool:
        return self.live is not None


def set_settings(settings: DashboardSettings) -> None:
    st.session_state[SETTINGS_KEY] = settings


def settings() -> DashboardSettings:
    return st.session_state[SETTINGS_KEY]


@contextmanager
def api_client() -> Iterator[ApiClient]:
    client = ApiClient(settings())
    try:
        yield client
    finally:
        client.close()


def check_status() -> ApiStatus:
    with api_client() as client:
        try:
            live = client.live()
            ready = client.readiness()
        except DashboardApiError as error:
            status = ApiStatus(None, None, error)
        else:
            status = ApiStatus(live, ready, None)
    st.session_state[STATUS_KEY] = status
    return status


def status() -> ApiStatus:
    return st.session_state.get(STATUS_KEY) or check_status()


def require_api() -> ApiStatus:
    """Stop the page with start-up help when the API cannot be reached."""

    current = status()
    if current.reachable:
        return current
    st.error("Cannot reach the gateway API.")
    if current.error is not None:
        st.caption(current.error.message)
    st.caption(f"Configured address: {settings().api_base_url}")
    st.info(
        "On Render, a sleeping free service takes 30-60 seconds to wake: open the "
        "API address once, then press Refresh. Locally, start the API first."
    )
    st.code(".\\scripts\\run-dev.ps1", language="powershell")
    st.stop()
    return current  # pragma: no cover - st.stop raises


def render_api_error(error: DashboardApiError) -> None:
    messages = {
        "authentication_required": "The API needs an admin key (DASHBOARD_ADMIN_API_KEY).",
        "permission_denied": "The configured key is not an administrator key.",
        "rate_limit_exceeded": "The gateway's rate limit was reached. Wait a minute, then retry.",
        "monitoring_unavailable": "Monitoring needs the database; check the API's readiness.",
        "persistence_unavailable": "Request history needs the database; check readiness.",
        "model_catalog_unavailable": "The approved model list is not enabled on this gateway.",
    }
    if error.code in messages:
        st.warning(messages[error.code])
    else:
        st.error(error.message)
