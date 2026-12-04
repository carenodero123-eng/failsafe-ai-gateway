"""Overview: what the gateway is, its live state, and how a request travels."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from dashboard import animation, ui
from dashboard.client import DashboardApiError

# Drop a recorded walkthrough here and it appears on this page.
VIDEO = Path(__file__).resolve().parent.parent / "Assets" / "walkthrough.mp4"


def render_home() -> None:
    ui.page_header(
        "FailSafe AI Gateway",
        "Middleware between applications and AI providers. Applications send one "
        "kind of request; the gateway decides which AI answers, keeps it within "
        "time and budget, recovers when a provider fails, and checks the answer.",
    )
    ui.require_api()

    runtime = None
    with ui.api_client() as client:
        try:
            runtime = client.runtime_status()
        except DashboardApiError:
            runtime = None
        try:
            report = client.monitoring_summary(window="24h")
        except DashboardApiError:
            report = None

    effective = (runtime or {}).get("effective", {}) if runtime else {}
    providers = (runtime or {}).get("providers", []) if runtime else []
    default = effective.get("default_provider")

    cols = st.columns(4)
    ready = ui.status().ready
    cols[0].metric("Gateway", "Ready" if ready and ready.status == "ready" else "Not ready")
    cols[1].metric("Default provider", animation.provider_label(default) if default else "unknown")
    cols[2].metric(
        "Backup path",
        animation.provider_label(effective.get("secondary_provider"))
        if effective.get("secondary_provider")
        else ("Offline fallback" if effective.get("fallback_provider") else "None"),
    )
    cols[3].metric("Requests, last 24 h", f"{report.totals.requests:,}" if report else "n/a")

    st.subheader("How a request travels")
    st.iframe(animation.architecture_html(default, providers), height=330)
    st.caption(
        "The highlighted provider is the current default. Change it on the Control page and "
        "this picture, and every application's next request, follow, with no change to the "
        "applications."
    )

    st.subheader("What you can do here")
    left, middle, right = st.columns(3)
    with left.container(border=True):
        st.markdown("**Try it**")
        st.write("Turn an IT problem into a ticket through the gateway and watch its route.")
    with middle.container(border=True):
        st.markdown("**Failure demo**")
        st.write("Make a provider time out, fail or answer nonsense, and see the gateway recover.")
    with right.container(border=True):
        st.markdown("**Control**")
        st.write("Swap providers, change timeouts, retries and budget, approve or retire models.")

    if VIDEO.is_file():
        st.subheader("Walkthrough video")
        st.video(str(VIDEO))
