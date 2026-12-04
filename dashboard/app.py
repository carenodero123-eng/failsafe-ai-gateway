"""Operations console for the FailSafe AI Gateway, laid out like the brief.

Run with ``streamlit run dashboard/app.py``. This file sets up the page, the
sidebar and the navigation; every page lives in ``dashboard/screens/`` and
renders from ``dashboard/views/``.

* **Project**: the problem, the solution, and where each requirement is shown.
* **M4**: adapter (fake + live), reliability (timeouts, retries, budget,
  fallback), the AI feature (fault report to fixed fields), the request log
  and model changes.
* **M5**: fault injection, the four test kinds, regression suite and CI gate.
* **M6**: P50/P95 latency and cost per accepted result.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

# Hosts that run this file directly (Streamlit Community Cloud) do not install
# the project, so make the ``dashboard`` package importable from the repo root.
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import streamlit as st  # noqa: E402

from dashboard import ui  # noqa: E402
from dashboard.access import (  # noqa: E402
    AccessConfigurationError,
    configured_password,
    password_matches,
)
from dashboard.config import (  # noqa: E402
    DashboardConfigurationError,
    DashboardSettings,
    load_dashboard_settings,
)

PAGES_DIR = Path(__file__).resolve().parent / "screens"


def _page(file: str, title: str, icon: str, *, default: bool = False) -> st.Page:
    return st.Page(PAGES_DIR / file, title=title, icon=icon, default=default)


PAGES = {
    "Project": [
        ("overview.py", "Overview", ":material/home:", True),
    ],
    "M4 · Adapter & reliability": [
        ("adapter.py", "Adapter", ":material/hub:", False),
        ("reliability.py", "Reliability", ":material/shield:", False),
        ("ai_feature.py", "AI feature", ":material/description:", False),
        ("request_log.py", "Request log", ":material/receipt_long:", False),
        ("model_changes.py", "Model changes", ":material/inventory_2:", False),
    ],
    "M5 · Quality gate": [
        ("fault_injection.py", "Fault injection", ":material/bolt:", False),
        ("tests.py", "Tests", ":material/task_alt:", False),
        ("regression.py", "Regression & CI gate", ":material/fact_check:", False),
    ],
    "M6 · Cost & latency": [
        ("latency.py", "Latency (P50, P95)", ":material/speed:", False),
        ("cost.py", "Cost per accepted result", ":material/payments:", False),
    ],
}


def _configure_sidebar() -> DashboardSettings:
    try:
        environment_settings = load_dashboard_settings()
    except DashboardConfigurationError as error:
        st.sidebar.error(str(error))
        st.stop()
    with st.sidebar.expander("Connection", expanded=False):
        key_input: str | None = None
        if environment_settings.admin_api_key is not None:
            # The address is fixed when the server supplies the admin key:
            # otherwise a visitor could point the console at their own host
            # and receive the key in the Authorization header.
            base_url = environment_settings.api_base_url
            st.caption(f"API: {base_url}")
            st.caption("Admin key loaded from DASHBOARD_ADMIN_API_KEY.")
        else:
            base_url = st.text_input(
                "API base URL",
                value=environment_settings.api_base_url,
                key="api_base_url",
            )
            key_input = st.text_input(
                "Admin API key",
                type="password",
                key="admin_key",
                help=(
                    "Held in this browser session only. It is never written "
                    "to disk, URLs, or logs."
                ),
            )
        try:
            settings = (
                environment_settings
                if environment_settings.admin_api_key is not None
                else environment_settings.with_admin_key(key_input)
            )
            settings = replace(settings, api_base_url=base_url)
        except DashboardConfigurationError as error:
            st.error(str(error))
            st.stop()
        if settings.is_remote_plain_http:
            st.warning(
                "This remote API uses plain HTTP. The admin key would cross "
                "the network unencrypted; use HTTPS or a local tunnel."
            )
    if st.sidebar.button("Refresh", key="refresh_dashboard", width="stretch", icon=":material/refresh:"):
        st.rerun()
    return settings


def _render_status(status: ui.ApiStatus) -> None:
    with st.sidebar:
        if status.live is None:
            ui.tags([("Gateway offline", "bad")])
            return
        ready = status.ready is not None and status.ready.status == "ready"
        ui.tags([("Gateway ready", "ok") if ready else ("Gateway not ready", "warn")])
        st.caption(f"{status.live.environment} · API v{status.live.version}")
        if not ready and status.ready is not None:
            checks = ", ".join(
                f"{name}: {state}" for name, state in sorted(status.ready.checks.items())
            )
            st.warning(f"Not ready ({checks}).")


def _signed_in() -> bool:
    """Show the sign-in screen when DASHBOARD_PASSWORD is set."""

    try:
        password = configured_password()
    except AccessConfigurationError as error:
        st.error(str(error))
        return False
    if password is None or st.session_state.get("console_authenticated"):
        return True
    st.markdown("## :material/shield: FailSafe AI Gateway")
    st.caption("Operations console · please sign in")
    with st.form("console_login"):
        given = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if password_matches(given, password):
                st.session_state["console_authenticated"] = True
                st.rerun()
            st.error("Wrong password.")
    return False


def main() -> None:
    st.set_page_config(
        page_title="FailSafe AI Gateway Operations",
        page_icon=":material/shield:",
        layout="wide",
    )
    ui.inject_css()
    if not _signed_in():
        st.stop()
    navigation = st.navigation(
        {
            section: [_page(*entry[:3], default=entry[3]) for entry in entries]
            for section, entries in PAGES.items()
        },
        position="sidebar",
        expanded=True,
    )
    with st.sidebar:
        st.markdown("**FailSafe AI Gateway**")
        st.caption("Operations console")
    settings = _configure_sidebar()
    ui.set_settings(settings)
    _render_status(ui.check_status())
    navigation.run()


main()
