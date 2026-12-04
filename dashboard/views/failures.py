"""Fault injection: make a provider fail on purpose and watch the adapter recover."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from dashboard import animation, ui
from dashboard.client import DashboardApiError
from dashboard.examples import DEFAULT_EXAMPLES
from dashboard.views.common import load_providers, show_result

RESULT_KEY = "failure_result"
MESSAGE = DEFAULT_EXAMPLES[2][1]  # the Outlook example: an ordinary fault report


@dataclass(frozen=True)
class Scenario:
    model: str
    title: str
    problem: str
    response: str


SCENARIOS = (
    Scenario("timeout", "Provider too slow", "The provider never answers.",
             "Each attempt is cut off at the timeout, retried, then the backup answers."),
    Scenario("outage", "Provider down", "The provider cannot be reached.",
             "Retries with growing pauses, then the backup answers. Repeated failures open "
             "the circuit breaker, so later requests skip the broken provider at once."),
    Scenario("rate-limit", "Too many requests", "The provider answers 429.",
             "Treated as temporary: retried, then the backup answers."),
    Scenario("server-error", "Provider error", "The provider answers 500.",
             "Retried, then the backup answers."),
    Scenario("flaky", "One-off glitch", "The provider fails once, then works.",
             "One retry recovers; no backup needed."),
    Scenario("wrong-key", "Wrong API key", "The provider rejects the key (401).",
             "Not retried (retrying cannot fix a key); the backup answers at once."),
    Scenario("bad-output", "Nonsense answer", "The provider answers, but not with ticket JSON.",
             "The answer is checked and rejected; the rule-based extractor fills the ticket "
             "from the original message. Nothing is invented."),
    Scenario("slow", "Slow but fine", "The provider takes about 2 seconds.",
             "Within the timeout, so it simply answers."),
)


def render_failures() -> None:
    ui.page_header(
        "M5 · Fault injection",
        "Faults are injected on purpose to prove the adapter copes. Live: each button sends "
        "the same fault report to the fault simulator, a provider that fails in one way. "
        "Automated: 31 fault-matrix cases run on every change.",
    )
    ui.require_api()
    providers = {p.name for p in load_providers()}
    if "faults" not in providers:
        st.info(
            "The fault simulator is not switched on for this gateway. Set "
            "FAULT_SIMULATOR_ENABLED=true (and use config/model_versions.groq.json) to "
            "enable these demonstrations."
        )
        return

    runtime = _runtime()
    effective = runtime.get("effective", {}) if runtime else {}
    _timing_bar(effective)

    cols = st.columns(4)
    for index, scenario in enumerate(SCENARIOS):
        with cols[index % 4].container(border=True):
            st.markdown(f"**{scenario.title}**")
            st.caption(scenario.problem)
            if st.button("Run", key=f"fail_{scenario.model}", width="stretch"):
                _run(scenario)

    result = st.session_state.get(RESULT_KEY)
    if result:
        scenario, probe = result
        st.subheader(f"Result: {scenario.title}")
        st.markdown(f"**What the gateway should do:** {scenario.response}")
        show_result("helpdesk", probe)

    latest = _runtime()  # read again: the demo just run may have opened a circuit
    if latest:
        _circuits(latest)


def _runtime() -> dict | None:
    with ui.api_client() as client:
        try:
            return client.runtime_status()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return None


def _timing_bar(effective: dict) -> None:
    timeout = float(effective.get("timeout_seconds") or 0)
    attempts = int(effective.get("max_attempts") or 1)
    backup = effective.get("secondary_provider") or (
        "offline fallback" if effective.get("fallback_provider") else "none"
    )
    left, right = st.columns([3, 1])
    left.markdown(
        f"Current rules: timeout **{timeout:g} s** per attempt, **{attempts}** attempt(s) per "
        f"provider, backup: **{animation.provider_label(backup)}**. "
        f"The timeout demo takes about {timeout * attempts:.0f} s."
    )
    if right.button("Use quick demo timings", key="fail_quick", width="stretch",
                    help="Timeout 3 s and 2 attempts, so every demo finishes quickly."):
        with ui.api_client() as client:
            try:
                client.change_runtime({"timeout_seconds": 3, "max_attempts": 2})
            except DashboardApiError as error:
                ui.render_api_error(error)
        st.rerun()


def _run(scenario: Scenario) -> None:
    with st.spinner(f"{scenario.title}: waiting for the gateway…"), ui.api_client() as client:
        try:
            probe = client.summarize_message(MESSAGE, provider="faults", model=scenario.model)
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    st.session_state[RESULT_KEY] = (scenario, probe)


def _circuits(runtime: dict) -> None:
    st.subheader("Circuit breakers")
    st.caption(
        "A circuit opens after repeated failures of one provider; while open, the gateway "
        "skips that provider instead of waiting for it, then tries it again after the "
        "recovery time."
    )
    rows = [
        {
            "Provider": animation.provider_label(c["provider"]),
            "State": {"closed": "closed (normal)", "open": "OPEN (skipped)",
                      "half_open": "testing again"}.get(c["state"], c["state"]),
            "Recent failures": c["failure_count"],
            "Reopens in": (
                f"{c['recovery_remaining_seconds']:.0f} s"
                if c.get("recovery_remaining_seconds") else ""
            ),
        }
        for c in runtime.get("circuits", [])
    ]
    st.dataframe(rows, hide_index=True, width="stretch")
    if st.button("Reset circuit breakers", key="fail_reset_circuits"):
        with ui.api_client() as client:
            try:
                client.reset_circuits()
            except DashboardApiError as error:
                ui.render_api_error(error)
        st.rerun()
