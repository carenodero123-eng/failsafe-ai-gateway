"""Shared look and session plumbing for every dashboard page.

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

# Vivid accents, all readable with white text and on white backgrounds.
ACCENTS = {
    "teal": "#0D9488",
    "blue": "#2563EB",
    "amber": "#D97706",
    "coral": "#E11D48",
    "violet": "#7C3AED",
    "green": "#16A34A",
    "pink": "#DB2777",
    "orange": "#EA580C",
    "gray": "#64748B",
}

# Soft background tints that pair with each accent.
TINTS = {
    "teal": "#E6FFFA",
    "blue": "#EFF6FF",
    "amber": "#FFFBEB",
    "coral": "#FFF1F2",
    "violet": "#F5F3FF",
    "green": "#F0FDF4",
    "pink": "#FDF2F8",
    "orange": "#FFF7ED",
    "gray": "#F8FAFC",
}

_METRIC_CYCLE = ("violet", "blue", "teal", "pink")
_FLOW_COLORS = ("violet", "blue", "teal", "green", "amber", "orange", "pink", "coral")


def _metric_rules() -> str:
    rules = []
    for index, name in enumerate(_METRIC_CYCLE, start=1):
        rules.append(
            f'div[data-testid="stColumn"]:nth-of-type(4n+{index}) '
            f'div[data-testid="stMetric"] {{ border-left-color: {ACCENTS[name]}; '
            f"background: linear-gradient(135deg, {TINTS[name]} 0%, #FFFFFF 70%); }}"
        )
    return "\n".join(rules)


_CSS = """
<style>
.block-container { padding-top: 1.6rem; max-width: 1400px; }
/* Gradient page header */
.hero { background: linear-gradient(120deg, #7C3AED 0%, #2563EB 48%, #0D9488 100%);
        color: #FFFFFF; border-radius: 18px; padding: 22px 28px 24px; margin: 0 0 20px;
        box-shadow: 0 10px 28px rgba(76, 29, 149, .18); }
.hero .eyebrow { color: rgba(255,255,255,.85); font-weight: 700; letter-spacing: 2px;
        font-size: .76rem; text-transform: uppercase; }
.hero h1 { color: #FFFFFF; font-size: 2.05rem; margin: .2rem 0 .35rem; line-height: 1.15;
        padding: 0; }
.hero p { color: rgba(255,255,255,.92); font-size: 1.02rem; margin: 0; max-width: 980px; }
/* KPI cards: colour cycles across each row */
div[data-testid="stMetric"] { background: #FFFFFF; border-radius: 14px; padding: 14px 18px;
        border-left: 6px solid #7C3AED; box-shadow: 0 4px 14px rgba(31, 41, 55, .06); }
div[data-testid="stMetricLabel"] p { color: #475569; font-weight: 700; }
div[data-testid="stMetricValue"] { color: #1F2937; }
METRIC_RULES
/* Pills, cards, flows */
.pill { display: inline-block; padding: 3px 12px; border-radius: 999px; font-size: .8rem;
        font-weight: 700; margin: 0 6px 6px 0; color: #FFFFFF; }
.card { background: #FFFFFF; border: 1px solid #E5E8F2; border-radius: 16px;
        padding: 16px 18px; height: 100%; box-shadow: 0 4px 14px rgba(31, 41, 55, .05); }
.card h4 { margin: 0 0 6px; font-size: 1.05rem; color: #1F2937; padding: 0; }
.card p { color: #475569; margin: 0 0 6px; font-size: .93rem; }
.card .label { font-size: .72rem; font-weight: 800; letter-spacing: 1.2px;
        text-transform: uppercase; margin-top: 8px; }
.flow { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 8px 0 4px; }
.flow .node { padding: 7px 13px; border-radius: 10px; color: #FFFFFF; font-weight: 700;
        font-size: .86rem; }
.flow .arrow { color: #94A3B8; font-weight: 800; }
.band { border-radius: 10px; padding: 9px 14px; color: #FFFFFF; font-weight: 800;
        font-size: 1.02rem; margin: 0 0 10px; }
.note { color: #64748B; font-size: .88rem; }
</style>
""".replace("METRIC_RULES", _metric_rules())


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def hero(eyebrow: str, title: str, subtitle: str = "") -> None:
    st.markdown(
        f'<div class="hero"><div class="eyebrow">{html.escape(eyebrow)}</div>'
        f"<h1>{html.escape(title)}</h1>"
        f"<p>{html.escape(subtitle)}</p></div>",
        unsafe_allow_html=True,
    )


def pill(text: str, accent: str = "teal") -> str:
    color = ACCENTS.get(accent, ACCENTS["gray"])
    return f'<span class="pill" style="background:{color}">{html.escape(text)}</span>'


def pills(items: Sequence[tuple[str, str]]) -> None:
    st.markdown("".join(pill(text, accent) for text, accent in items), unsafe_allow_html=True)


def card(
    title: str,
    body: str,
    *,
    accent: str = "teal",
    labels: Sequence[tuple[str, str]] = (),
) -> None:
    """A tinted info card. ``labels`` are (label, text) rows under the body."""

    color = ACCENTS.get(accent, ACCENTS["gray"])
    tint = TINTS.get(accent, TINTS["gray"])
    rows = "".join(
        f'<div class="label" style="color:{color}">{html.escape(label)}</div>'
        f"<p>{html.escape(text)}</p>"
        for label, text in labels
    )
    st.markdown(
        f'<div class="card" style="border-top:5px solid {color};'
        f'background:linear-gradient(180deg,{tint} 0%,#FFFFFF 65%)">'
        f"<h4>{html.escape(title)}</h4><p>{html.escape(body)}</p>{rows}</div>",
        unsafe_allow_html=True,
    )


def band(title: str, accent: str = "violet") -> None:
    """A coloured title strip, used at the top of bordered containers."""

    color = ACCENTS.get(accent, ACCENTS["gray"])
    st.markdown(
        f'<div class="band" style="background:{color}">{html.escape(title)}</div>',
        unsafe_allow_html=True,
    )


def flow(steps: Sequence[str]) -> None:
    """A left-to-right chain of colourful labelled boxes."""

    parts = []
    for index, step in enumerate(steps):
        if index:
            parts.append('<span class="arrow">→</span>')
        color = ACCENTS[_FLOW_COLORS[index % len(_FLOW_COLORS)]]
        parts.append(
            f'<span class="node" style="background:{color}">{html.escape(step)}</span>'
        )
    st.markdown(f'<div class="flow">{"".join(parts)}</div>', unsafe_allow_html=True)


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
    st.error("Cannot reach the FailSafe AI Gateway API.")
    if current.error is not None:
        st.caption(current.error.message)
    st.caption(f"Configured base URL: {settings().api_base_url}")
    st.info("Start the API, then confirm the base URL and admin key in the sidebar.")
    st.code(".\\scripts\\run-dev.ps1", language="powershell")
    st.stop()
    return current  # pragma: no cover - st.stop raises


def render_api_error(error: DashboardApiError) -> None:
    if error.code == "authentication_required":
        st.error(
            "The API requires an admin key. Enter one in the sidebar "
            "or set DASHBOARD_ADMIN_API_KEY."
        )
    elif error.code == "permission_denied":
        st.error("The provided API key does not have administrator access.")
    elif error.code == "rate_limit_exceeded":
        st.warning("The API rate limit was exceeded. Wait, then refresh.")
    elif error.code == "monitoring_unavailable":
        st.warning(
            "Durable cost and latency monitoring is unavailable. Enable "
            "DATABASE_ENABLED, apply migrations, and confirm readiness."
        )
    elif error.code == "persistence_unavailable":
        st.warning("Request history is unavailable. Check the database and readiness.")
    elif error.code == "model_catalog_unavailable":
        st.info(
            "The model-version catalog is disabled. Set "
            "MODEL_VERSION_MANIFEST to enable it."
        )
    else:
        st.error(error.message)
        if error.retryable:
            st.caption("This error may be temporary; use Refresh to retry.")


def status_badge(outcome: str) -> str:
    """Plain-text badge for tables (emoji + word, never colour alone)."""

    return {
        "passed": "✅ passed",
        "pass": "✅ pass",
        "success": "✅ success",
        "ok": "✅ ok",
        "failed": "❌ failed",
        "fail": "❌ fail",
        "error": "❌ error",
        "skipped": "⏭️ skipped",
        "skip": "⏭️ skipped",
        "degraded": "⚠️ degraded",
        "rate_limited": "⏳ rate limited",
    }.get(outcome, outcome)
