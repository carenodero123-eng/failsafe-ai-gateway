"""Start here: the project in short, and how a request travels."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from dashboard import animation, ui
from dashboard.client import DashboardApiError

# Drop a recorded walkthrough here and it appears on the overview.
VIDEO = Path(__file__).resolve().parent.parent / "Assets" / "walkthrough.mp4"

BLOCKS = (
    ("Fake provider", "Offline stand-in for an AI: free, instant, repeatable."),
    ("Live provider", "A real AI (Groq) behind the same interface."),
    ("Timeouts", "Every call has a deadline, so nothing hangs forever."),
    ("Retries", "Temporary failures are tried again, a limited number of times."),
    ("Budget limit", "Cost is checked before each call, so spending cannot run away."),
    ("Fallback", "If the AI fails or answers nonsense, a backup still gives a result."),
)

BRIEF = (
    ("Use AI without being tied to one provider", "Gateway settings: swap the default provider live"),
    ("A local fake and one live provider", "Feature tests 1 and 2; Providers"),
    ("Timeouts and retries", "Feature tests 3 and 4; Failure scenarios"),
    ("Budget limit", "Feature test 5; Gateway settings"),
    ("Deterministic fallback", "Feature test 6; Failure scenarios (nonsense answer)"),
    ("Regression testing and model changes", "Test suites; Model versions"),
    ("Cost and latency monitoring (P50/P95)", "Live monitor; Requests"),
)


def render_overview() -> None:
    ui.page_header(
        "FailSafe AI Gateway",
        "A middleware layer between applications and AI providers. Applications send "
        "one kind of request; the gateway picks the AI, keeps the call within time and "
        "budget, recovers when a provider fails, and checks the answer.",
    )
    status = ui.status()
    runtime = None
    if status.reachable:
        with ui.api_client() as client:
            try:
                runtime = client.runtime_status()
            except DashboardApiError:
                runtime = None
    effective = runtime["effective"] if runtime else {}
    cols = st.columns(3)
    ready = status.ready is not None and status.ready.status == "ready"
    cols[0].metric("Gateway", "Ready" if ready else ("Not ready" if status.reachable else "Offline"))
    cols[1].metric("Answering now", animation.provider_label(effective.get("default_provider")) if effective else "n/a")
    cols[2].metric("Tests", "400+ automated, 15 live")

    st.subheader("Why it is needed")
    st.markdown(
        "- **Outages:** if an application calls one AI directly, the AI's outage is the application's outage.\n"
        "- **Lock-in:** changing AI company means changing every application.\n"
        "- **Cost:** retries and unusable answers cost money nobody measures.\n"
        "- **Silent changes:** a new model version can quietly break the output."
    )

    st.subheader("Six building blocks")
    cols = st.columns(3)
    for index, (title, text) in enumerate(BLOCKS):
        with cols[index % 3].container(border=True):
            st.markdown(f"**{index + 1}. {title}**")
            st.caption(text)

    st.subheader("How the brief is covered")
    st.dataframe(
        [{"Requirement": need, "Where to see it": where} for need, where in BRIEF],
        hide_index=True,
        width="stretch",
    )

    if VIDEO.is_file():
        st.subheader("Walkthrough video")
        st.video(str(VIDEO))


def render_how() -> None:
    ui.page_header(
        "How it works",
        "Every request passes the same five steps, whichever application sent it and "
        "whichever AI answers.",
    )
    runtime = None
    if ui.status().reachable:
        with ui.api_client() as client:
            try:
                runtime = client.runtime_status()
            except DashboardApiError:
                runtime = None
    default = runtime["effective"]["default_provider"] if runtime else None
    providers = runtime["providers"] if runtime else []
    st.iframe(animation.architecture_html(default, providers), height=330)
    st.caption("The highlighted provider answers by default. Change it in Settings → Gateway settings.")

    st.subheader("The five steps")
    st.markdown(
        "1. **Gate checks:** valid key, within the rate limit and the budget. Otherwise refused at once.\n"
        "2. **Model approval:** the model must be on the approved list.\n"
        "3. **Protected call:** a deadline per attempt, a few retries for temporary errors, and a "
        "circuit breaker that skips a provider that keeps failing.\n"
        "4. **Backup:** if the provider still fails, a backup provider or the offline fallback answers.\n"
        "5. **Answer check and log:** the answer must have the right shape (for tickets, five fixed "
        "fields), otherwise rules fill only what the message states. Only metadata is logged."
    )

    st.subheader("Why it is middleware, not an application")
    st.dataframe(
        [
            {"": "Used by", "An application": "People doing a job", "This gateway": "Other programs"},
            {"": "Business data", "An application": "Owns it", "This gateway": "None"},
            {"": "Intelligence", "An application": "May have its own", "This gateway": "None: every answer comes from a provider"},
            {"": "Useful alone?", "An application": "Yes", "This gateway": "No: needs an application and a provider"},
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption(
        "This dashboard plays both sides: Test lab sends requests the way an application "
        "would, and Monitor and Settings are the operator's view of the gateway."
    )
