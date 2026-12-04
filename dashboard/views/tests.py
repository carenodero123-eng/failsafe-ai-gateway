"""Tests: automated results from CI, live checks, and a load burst."""

from __future__ import annotations

import os

import streamlit as st

from dashboard import ci, testing, ui
from dashboard.client import DashboardApiError
from dashboard.formatting import format_ms

CHECKS_KEY = "tests_checks"
LOAD_KEY = "tests_load"
SUITE_KEY = "tests_suite"


def render_suites() -> None:
    ui.page_header(
        "Test suites",
        "The automated tests check the code in isolation, with simulated providers and "
        "faults. They run on GitHub for every change.",
    )
    _ci()
    if _local_suites_enabled():
        st.divider()
        _local_suites()


def render_checks() -> None:
    ui.page_header("Live API checks", "Real HTTP requests against this running gateway.")
    _live_checks()


def render_load() -> None:
    ui.page_header("Load test", "Many requests at once: how fast, and what the rate limit does.")
    _load()


@st.cache_data(ttl=120, show_spinner=False)
def _latest_run() -> ci.CiRun | str:
    try:
        return ci.latest_run()
    except ci.CiUnavailable as error:
        return str(error)


def _ci() -> None:
    st.subheader("Latest run on GitHub")
    st.caption(
        "On every push GitHub runs the full suite (about 420 tests): compile, code checks, "
        "all tests, the fault-injection matrix, and the regression baselines. A failure "
        "blocks the change. They need a normal computer, so this hosted console shows the "
        "latest result instead of running them on its small free server."
    )
    run = _latest_run()
    if isinstance(run, str):
        st.warning(run)
        st.link_button("Open CI on GitHub", f"{ui.GITHUB_URL}/actions")
        return
    passed = run.conclusion == "success"
    cols = st.columns(3)
    cols[0].metric("Latest run", "Passed" if passed else (run.conclusion or run.status).capitalize())
    cols[1].metric("Commit", run.commit)
    cols[2].metric("Started (UTC)", run.started_at.replace("T", " ").replace("Z", "")[:16])
    st.caption(run.title)
    steps = [
        {"Step": step.name, "Result": {"success": "passed", "failure": "FAILED",
                                       "skipped": "skipped"}.get(step.conclusion or "", step.conclusion or "")}
        for step in run.steps
        if not step.name.lower().startswith(("set up job", "post ", "complete job"))
    ]
    if steps:
        st.dataframe(steps, hide_index=True, width="stretch")
    st.link_button("Open this run on GitHub", run.url)


def _live_checks() -> None:
    st.caption(
        "Fifteen real HTTP requests: health, both business endpoints, refusal of an "
        "unknown provider, a bad model and invalid input, logging, monitoring, the model "
        "list, a check that message text is never stored, and that admin pages need a key."
    )
    if st.button("Run live checks", type="primary", key="tests_run_checks"):
        ui.require_api()
        with st.spinner("Checking…"), ui.api_client() as client:
            try:
                st.session_state[CHECKS_KEY] = testing.run_contract_checks(client.probe)
            except DashboardApiError as error:
                ui.render_api_error(error)
    results = st.session_state.get(CHECKS_KEY)
    if results:
        counts = {o: sum(1 for r in results if r.outcome == o) for o in ("pass", "fail", "skip")}
        cols = st.columns(3)
        cols[0].metric("Passed", counts["pass"])
        cols[1].metric("Failed", counts["fail"])
        cols[2].metric("Skipped", counts["skip"])
        st.dataframe(
            [
                {"Check": r.title, "Expected": r.expectation,
                 "Result": {"pass": "passed", "fail": "FAILED", "skip": "skipped"}[r.outcome],
                 "Detail": r.detail, "Time": format_ms(r.elapsed_ms)}
                for r in results
            ],
            hide_index=True,
            width="stretch",
        )


def _load() -> None:
    st.caption(
        "Send many tickets at once to the offline Simulated AI and measure how fast the "
        "gateway answers. Going over the rate limit shows requests refused (429) before "
        "any provider is called, at no cost."
    )
    a, b, c = st.columns([1, 1, 1])
    total = a.number_input("Requests", 5, 200, 30, key="tests_load_total")
    concurrency = b.number_input("At the same time", 1, 20, 5, key="tests_load_conc")
    if c.button("Run burst", key="tests_load_run", width="stretch"):
        ui.require_api()
        settings = ui.settings()

        def send(_: int) -> testing.LoadOutcome:
            from dashboard.client import ApiClient

            with ApiClient(settings) as client:
                probe = client.summarize_message(
                    "My VPN disconnects every few minutes when I work from home.", provider="fake"
                )
            body = probe.payload if isinstance(probe.payload, dict) else {}
            return testing.LoadOutcome(
                probe.status_code, body.get("provider"), bool(body.get("fallback_used")),
                float(body.get("cost_usd") or 0),
            )

        with st.spinner("Sending…"):
            st.session_state[LOAD_KEY] = testing.run_load_test(
                send, total=int(total), concurrency=int(concurrency)
            )
    samples = st.session_state.get(LOAD_KEY)
    if samples:
        summary = testing.load_summary(samples, max(s.started_s for s in samples) or 1.0)
        cols = st.columns(4)
        cols[0].metric("Answered", summary["ok"])
        cols[1].metric("Refused (429)", summary["rate_limited"])
        cols[2].metric("Typical (P50)", format_ms(summary["p50_ms"]))
        cols[3].metric("Slow end (P95)", format_ms(summary["p95_ms"]))


def _local_suites_enabled() -> bool:
    flag = os.environ.get("DASHBOARD_LOCAL_TESTS", "true").strip().lower()
    return flag not in {"0", "false", "no", "off"} and testing.tests_available()


def _local_suites() -> None:
    st.subheader("Run automated tests on this computer")
    suites = {suite.title: suite for suite in testing.SUITES}
    a, b = st.columns([3, 1])
    title = a.selectbox("Suite", list(suites), key="tests_suite_pick")
    if b.button("Run", key="tests_suite_run", width="stretch"):
        progress = st.progress(0, text="Starting…")

        def on_line(line: str) -> None:
            value = testing.progress_from_line(line)
            if value is not None:
                progress.progress(min(value, 100), text=f"{value}%")

        with st.spinner(f"Running {title}…"):
            st.session_state[SUITE_KEY] = testing.run_suite(suites[title].key, on_line=on_line)
        progress.empty()
    result = st.session_state.get(SUITE_KEY)
    if result:
        counts = result.counts()
        cols = st.columns(4)
        cols[0].metric("Result", "Passed" if result.passed else "FAILED")
        cols[1].metric("Passed", counts.get("passed", 0))
        cols[2].metric("Failed", counts.get("failed", 0) + counts.get("error", 0))
        cols[3].metric("Time", f"{result.duration_s:.0f} s")
        failed = [c for step in result.steps for c in step.cases if c.outcome in ("failed", "error")]
        if failed:
            st.dataframe([{"Test": c.node, "Message": c.message} for c in failed],
                         hide_index=True, width="stretch")
