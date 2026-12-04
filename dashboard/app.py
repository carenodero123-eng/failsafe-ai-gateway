"""Streamlit operations console for the FailSafe AI Gateway.

Run with ``streamlit run dashboard/app.py``. This file sets up the page, the
sidebar connection settings and the navigation; every page lives in
``dashboard/screens/`` and renders from ``dashboard/views/``.

* **Start here**: project overview (with the animation video) and how it works.
* **Monitor**: live monitor, request history, providers, model versions, metrics.
* **Test lab**: feature tests (fake, live, timeouts, retries, budget, fallback),
  playground, failure scenarios, pytest suites, load test and API checks.
* **Data**: everything stored, viewable and downloadable as Excel.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import streamlit as st

from dashboard import __version__, ui
from dashboard.access import (
    AccessConfigurationError,
    configured_password,
    password_matches,
)
from dashboard.config import (
    DashboardConfigurationError,
    DashboardSettings,
    load_dashboard_settings,
)

PAGES_DIR = Path(__file__).resolve().parent / "screens"


def _page(file: str, title: str, icon: str, *, default: bool = False) -> st.Page:
    return st.Page(PAGES_DIR / file, title=title, icon=icon, default=default)


PAGES = {
    "Start here": [
        ("project_overview.py", "Project overview", ":material/home:", True),
        ("how_it_works.py", "How it works", ":material/account_tree:", False),
    ],
    "Monitor": [
        ("overview.py", "Live monitor", ":material/monitoring:", False),
        ("request_history.py", "Requests", ":material/receipt_long:", False),
        ("providers.py", "Providers", ":material/hub:", False),
        ("model_versions.py", "Model versions", ":material/inventory_2:", False),
        ("metrics.py", "Prometheus metrics", ":material/query_stats:", False),
    ],
    "Test lab": [
        ("features.py", "Feature tests", ":material/task_alt:", False),
        ("live_tests.py", "Live tests (real AI)", ":material/cloud_done:", False),
        ("playground.py", "Playground", ":material/science:", False),
        ("scenarios.py", "Failure scenarios", ":material/bolt:", False),
        ("suites.py", "Test suites", ":material/fact_check:", False),
        ("load_test.py", "Load test", ":material/speed:", False),
        ("api_checks.py", "Live API checks", ":material/verified:", False),
    ],
    "Data": [
        ("stored_data.py", "Stored data (Excel)", ":material/table_view:", False),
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
            ui.pills([("API offline", "coral")])
            return
        ready = status.ready is not None and status.ready.status == "ready"
        ui.pills(
            [
                ("API live", "green"),
                ("ready" if ready else "not ready", "green" if ready else "amber"),
                (status.live.environment, "blue"),
            ]
        )
        st.caption(
            f"API v{status.live.version} · dashboard v{__version__}"
        )
        if not ready and status.ready is not None:
            checks = ", ".join(
                f"{name}: {state}" for name, state in sorted(status.ready.checks.items())
            )
            st.warning(f"The API is not ready ({checks}).")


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
        st.markdown("### :material/shield: FailSafe AI Gateway")
        st.caption("Operations console & test lab")
    settings = _configure_sidebar()
    ui.set_settings(settings)
    _render_status(ui.check_status())
    navigation.run()


main()
