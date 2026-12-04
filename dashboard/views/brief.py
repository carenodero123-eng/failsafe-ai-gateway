"""Pages that follow the project brief, one requirement at a time.

Overview, then M4 (adapter, reliability, the AI feature, the request log,
model changes), M5 (fault injection, tests, regression suite and CI gate) and
M6 (P50/P95 latency, cost per accepted result). Each page says what the
requirement is in a line or two, lets you run it, and shows the evidence.
"""

from __future__ import annotations

import streamlit as st

from dashboard import animation, testing, ui
from dashboard.client import DashboardApiError
from dashboard.formatting import format_ms, format_percent, format_usd
from dashboard.views import control, features, monitor, tests

WINDOWS = {"Last hour": "1h", "Last 24 hours": "24h", "Last 7 days": "7d"}


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------

def render_overview() -> None:
    ui.page_header("FailSafe AI Gateway")
    st.markdown(
        "**The problem.** A department wants to use an AI service without being locked "
        "to one provider, and without breaking when that provider fails.\n\n"
        "**The solution.** Applications do not call the AI company directly. They call "
        "this **adapter**, and the adapter calls the AI. Because every request passes "
        "through it, the adapter can switch provider, stop waiting when the AI is slow, "
        "retry, keep within a budget, fall back to rules, and log what happened."
    )
    default = None
    if ui.status().reachable:
        with ui.api_client() as client:
            try:
                runtime = client.runtime_status()
                default = runtime["effective"]["default_provider"]
                providers = runtime["providers"]
            except DashboardApiError:
                providers = []
    else:
        providers = []
    st.iframe(animation.architecture_html(default, providers), height=330)

    st.subheader("The brief, and where to see each part")
    rows = [
        ("M4", "One adapter interface: local fake + one live provider", "M4 · Adapter"),
        ("M4", "Timeouts, retries, budget limit, deterministic fallback", "M4 · Reliability"),
        ("M4", "AI feature: a fault report summarised into fixed fields", "M4 · AI feature"),
        ("M4", "Request log that never stores secrets", "M4 · Request log"),
        ("M4", "Model changes", "M4 · Model changes"),
        ("M5", "Fault injection", "M5 · Fault injection"),
        ("M5", "Tests: timeouts, bad JSON, rate limit, model change", "M5 · Tests"),
        ("M5", "Regression suite rerun after a model version change; CI quality gate", "M5 · Regression & CI gate"),
        ("M6", "P50 and P95 latency", "M6 · Latency"),
        ("M6", "Cost per accepted result", "M6 · Cost"),
    ]
    st.dataframe(
        [{"Module": m, "Requirement": r, "Page": p} for m, r, p in rows],
        hide_index=True,
        width="stretch",
    )
    with st.expander("Why does it sit between the application and the AI? Could it be independent?"):
        st.markdown(
            "It sits in between because that is the only place it can do its job: to "
            "avoid lock-in and failures, the application must not call the AI company "
            "directly. It **is** independent as a service (it runs and is deployed on "
            "its own, and many applications can share it), but its purpose only exists "
            "when something calls it. With no application it does nothing; with no AI "
            "behind it, it can only use the rule-based fallback. That is what "
            "middleware means. In this dashboard, the test pages play the application."
        )


# --------------------------------------------------------------------------
# M4
# --------------------------------------------------------------------------

def render_adapter() -> None:
    ui.page_header(
        "M4 · Adapter",
        "One interface, two providers: a local fake (offline, free, repeatable) and a "
        "live one (Groq). Applications send the same request either way.",
    )
    ui.require_api()
    features.render_cards(["fake", "live"], run_all_key="adapter_run_all")

    st.subheader("Same request, every provider")
    if st.button("Send one fault report to each provider", key="adapter_same"):
        rows = []
        with ui.api_client() as client:
            for provider in client.providers():
                if provider.name == "faults":
                    continue
                probe = client.summarize_message(features.MESSAGE, provider=provider.name)
                body = probe.payload if isinstance(probe.payload, dict) else {}
                summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
                rows.append({
                    "Asked": animation.provider_label(provider.name),
                    "Answered by": animation.provider_label(body.get("provider")),
                    "HTTP": probe.status_code,
                    "Category": summary.get("category"),
                    "Priority": summary.get("priority"),
                    "Time": format_ms(probe.elapsed_ms),
                })
        st.session_state["adapter_rows"] = rows
    if st.session_state.get("adapter_rows"):
        st.dataframe(st.session_state["adapter_rows"], hide_index=True, width="stretch")
        st.caption("Same request body, same response shape: only the provider changed.")

    st.subheader("Swap the default provider")
    with ui.api_client() as client:
        try:
            runtime = client.runtime_status()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    names = [n for n in runtime["providers"] if n != "faults"]
    current = runtime["effective"]["default_provider"]
    left, right = st.columns([2, 1])
    choice = left.selectbox(
        "Requests that do not name a provider go to",
        names,
        index=names.index(current) if current in names else 0,
        format_func=animation.provider_label,
        key="adapter_default",
    )
    if right.button("Apply", key="adapter_apply", width="stretch") and choice != current:
        with ui.api_client() as client:
            try:
                client.change_runtime({"default_provider": choice})
            except DashboardApiError as error:
                st.error(error.message)
            else:
                st.toast(f"Default provider is now {animation.provider_label(choice)}.")
                st.rerun()
    st.caption("No application changes: the next request simply goes to the new provider.")


def render_reliability() -> None:
    ui.page_header(
        "M4 · Reliability",
        "What the adapter does when a provider is slow, fails or costs too much.",
    )
    ui.require_api()
    features.render_cards(["timeout", "retries", "budget", "fallback"], run_all_key="rel_run_all")
    with st.expander("Change the timeout, retries or budget"):
        with ui.api_client() as client:
            try:
                runtime = client.runtime_status()
            except DashboardApiError as error:
                ui.render_api_error(error)
                return
        control._settings_form(runtime)


def render_request_log() -> None:
    ui.page_header(
        "M4 · Request log",
        "Every request is logged with metadata only: time, provider, model, duration, "
        "tokens, cost, retries, fallback and outcome. The report text, the AI's answer and "
        "keys are never stored.",
    )
    ui.require_api()
    if st.button("Prove it: send a secret and search the log for it", type="primary", key="log_secret"):
        with st.spinner("Checking…"), ui.api_client() as client:
            results = testing.run_contract_checks(client.probe)
        check = next((r for r in results if r.key == "no_leak"), None)
        st.session_state["log_secret_result"] = check
    check = st.session_state.get("log_secret_result")
    if check is not None:
        (st.success if check.outcome == "pass" else st.error)(
            f"{'Passed' if check.outcome == 'pass' else 'Failed'}: {check.detail}"
        )
    st.subheader("Logged requests")
    monitor._requests()


def render_model_changes() -> None:
    ui.page_header(
        "M4 · Model changes",
        "Only models on the approved list can be used. A version change must be "
        "reviewed, and the regression suite reruns to show nothing else changed.",
    )
    ui.require_api()
    st.subheader("Try it: retire a model and watch requests be refused")
    a, b, c = st.columns(3)
    if a.button("1. Retire fake-large", key="mc_retire", width="stretch"):
        _model_step(lambda client: client.change_model("fake", "fake-large", {"status": "retired"}))
    if b.button("2. Ask for fake-large", key="mc_ask", width="stretch"):
        with ui.api_client() as client:
            probe = client.summarize_message(features.MESSAGE, provider="fake", model="fake-large")
        st.session_state["mc_probe"] = probe
    if c.button("3. Make it active again", key="mc_restore", width="stretch"):
        _model_step(lambda client: client.change_model("fake", "fake-large", {"status": "active"}))
    probe = st.session_state.get("mc_probe")
    if probe is not None:
        body = probe.payload if isinstance(probe.payload, dict) else {}
        error = body.get("error") if isinstance(body.get("error"), dict) else None
        if error:
            st.error(f"HTTP {probe.status_code}: {error.get('message')} ({error.get('code')})")
        else:
            st.success(f"HTTP {probe.status_code}: answered by {body.get('model')}.")
    st.subheader("Approved models")
    control._models()
    st.caption("After a version change, run the regression suite on M5 · Regression & CI gate.")


def _model_step(action) -> None:
    with ui.api_client() as client:
        try:
            action(client)
        except DashboardApiError as error:
            st.error(error.message)
            return
    st.rerun()


# --------------------------------------------------------------------------
# M5
# --------------------------------------------------------------------------

def render_brief_tests() -> None:
    ui.page_header(
        "M5 · Tests",
        "The four kinds of test the brief asks for. Each runs live against the "
        "gateway; the automated versions run on GitHub for every change.",
    )
    ui.require_api()
    local = features._local_tests()
    results = st.session_state.setdefault("brief_live", {})
    autos = st.session_state.setdefault("brief_auto", {})
    for suite in testing.BRIEF_TESTS:
        with st.container(border=True):
            st.markdown(f"**{suite.title}**")
            st.caption(suite.description)
            left, right = st.columns(2)
            if left.button("Run live", key=f"bt_live_{suite.key}", width="stretch"):
                with st.spinner("Running…"):
                    results[suite.key] = _brief_live(suite.key)
            if local:
                if right.button("Run automated tests", key=f"bt_auto_{suite.key}", width="stretch"):
                    with st.spinner("Running the automated tests…"):
                        autos[suite.key] = testing.run_suite(suite.key)
            else:
                right.caption("Automated: passing on GitHub (see Regression & CI gate).")
            if suite.key in results:
                outcome, text = results[suite.key]
                ui.tags([("Live: passed" if outcome else "Live: failed", "ok" if outcome else "bad")])
                st.markdown(text)
            if suite.key in autos:
                run = autos[suite.key]
                counts = run.counts()
                ui.tags([(f"Automated: {counts.get('passed', 0)} passed, "
                          f"{counts.get('failed', 0) + counts.get('error', 0)} failed",
                          "ok" if run.passed else "bad")])


def _brief_live(key: str) -> tuple[bool, str]:
    with ui.api_client() as client:
        providers = {p.name for p in client.providers()}
        if key == "brief_timeouts":
            if "faults" not in providers:
                return False, "The fault simulator is off on this gateway."
            client.reset_circuits()
            probe = client.summarize_message(features.MESSAGE, provider="faults", model="timeout")
            body = probe.payload if isinstance(probe.payload, dict) else {}
            ok = body.get("fallback_reason") == "provider_timeout"
            return ok, (f"The provider never answered; it was cut off and the backup answered "
                        f"after {format_ms(probe.elapsed_ms)}." if ok else f"Unexpected: HTTP {probe.status_code}.")
        if key == "brief_bad_json":
            if "faults" not in providers:
                return False, "The fault simulator is off on this gateway."
            client.reset_circuits()
            probe = client.summarize_message(features.MESSAGE, provider="faults", model="bad-output")
            body = probe.payload if isinstance(probe.payload, dict) else {}
            ok = body.get("extraction") == "deterministic" and body.get("extraction_reason") == "ai_invalid_json"
            return ok, ("The AI answered text instead of JSON; it was rejected and the fields were "
                        "filled by rules." if ok else f"Unexpected: HTTP {probe.status_code}.")
        if key == "brief_rate_limit":
            original = client.runtime_status()["effective"]["rate_limit_requests"]
            client.change_runtime({"rate_limit_requests": 3})
            try:
                codes = [client.generate("rate limit test", provider="fake", max_tokens=8).status_code
                         for _ in range(5)]
            finally:
                client.change_runtime({"rate_limit_requests": original})
            ok = 429 in codes
            return ok, (f"Limit set to 3 per minute, 5 requests sent: {codes}. Extra requests were "
                        f"refused with 429 before any provider was called. Limit restored to {original}."
                        if ok else f"No 429 seen: {codes}.")
        if key == "brief_model_change":
            client.change_model("fake", "fake-large", {"status": "retired"})
            try:
                refused = client.summarize_message(features.MESSAGE, provider="fake", model="fake-large")
            finally:
                client.change_model("fake", "fake-large", {"status": "active"})
            again = client.summarize_message(features.MESSAGE, provider="fake", model="fake-large")
            body = refused.payload if isinstance(refused.payload, dict) else {}
            code = (body.get("error") or {}).get("code") if isinstance(body.get("error"), dict) else None
            ok = code == "model_retired" and again.status_code == 200
            return ok, ("Retired fake-large: request refused (model_retired). Made it active again: "
                        "request answered." if ok else f"Unexpected: {refused.status_code}, {again.status_code}.")
    raise KeyError(key)


def render_regression() -> None:
    ui.page_header(
        "M5 · Regression suite & CI gate",
        "The regression suite pins the exact shape of every response. After a model version "
        "change it is rerun: if anything else changed, it fails. GitHub runs it, with all "
        "other tests, on every push; a failure blocks the change (the CI quality gate).",
    )
    tests._ci()
    if features._local_tests():
        st.subheader("Rerun here")
        a, b = st.columns(2)
        if a.button("Rerun the regression suite", type="primary", key="reg_run", width="stretch"):
            with st.spinner("Running…"):
                st.session_state["reg_result"] = testing.run_suite("regression")
        if b.button("Run the full CI gate locally", key="reg_gate", width="stretch"):
            with st.spinner("Running compile, lint, all tests, fault matrix, regression…"):
                st.session_state["reg_result"] = testing.run_suite("ci_gate")
        run = st.session_state.get("reg_result")
        if run is not None:
            counts = run.counts()
            ui.tags([(f"{run.title}: {'passed' if run.passed else 'FAILED'} "
                      f"({counts.get('passed', 0)} passed, {counts.get('failed', 0)} failed, "
                      f"{run.duration_s:.0f} s)", "ok" if run.passed else "bad")])


# --------------------------------------------------------------------------
# M6
# --------------------------------------------------------------------------

def _report():
    label = st.segmented_control("Period", list(WINDOWS), default="Last 24 hours", key="m6_window") or "Last 24 hours"
    with ui.api_client() as client:
        try:
            return client.monitoring_summary(window=WINDOWS[label])
        except DashboardApiError as error:
            ui.render_api_error(error)
            return None


def render_latency() -> None:
    ui.page_header(
        "M6 · Latency (P50 and P95)",
        "P50: half of the requests were faster than this. P95: 95% were faster; it shows "
        "the slow tail that an average hides.",
    )
    ui.require_api()
    report = _report()
    if report is not None:
        cols = st.columns(4)
        cols[0].metric("Requests", f"{report.totals.requests:,}")
        cols[1].metric("P50", format_ms(report.totals.latency.p50_ms))
        cols[2].metric("P95", format_ms(report.totals.latency.p95_ms))
        cols[3].metric("Average", format_ms(report.totals.latency.average_ms))
        if report.by_provider:
            st.dataframe(
                [{"Provider": animation.provider_label(r.provider), "Requests": r.requests,
                  "P50": format_ms(r.latency.p50_ms), "P95": format_ms(r.latency.p95_ms)}
                 for r in report.by_provider],
                hide_index=True, width="stretch",
            )
    st.subheader("Generate traffic")
    tests._load()


def render_cost() -> None:
    ui.page_header(
        "M6 · Cost per accepted result",
        "Total spend, including retries and unusable answers, divided by the results "
        "that were actually usable. It shows what a useful answer really costs.",
    )
    ui.require_api()
    report = _report()
    if report is None:
        return
    t = report.totals
    cols = st.columns(4)
    cols[0].metric("Total spend", format_usd(t.cost_usd))
    cols[1].metric("Accepted results", f"{t.accepted:,}")
    cols[2].metric("Cost per accepted result", format_usd(t.cost_per_accepted_result_usd))
    cols[3].metric("Cost per request", format_usd(t.cost_per_request_usd))
    st.markdown(
        f"**{format_usd(t.cost_usd)}** spent ÷ **{t.accepted:,}** accepted results = "
        f"**{format_usd(t.cost_per_accepted_result_usd)}** per accepted result. "
        f"Accepted rate: {format_percent(t.accepted_rate)}."
    )
    if report.by_provider:
        st.dataframe(
            [{"Provider": animation.provider_label(r.provider), "Requests": r.requests,
              "Spend": format_usd(r.cost_usd),
              "Per accepted result": format_usd(r.cost_per_accepted_result_usd)}
             for r in report.by_provider],
            hide_index=True, width="stretch",
        )
    st.caption("The offline fake costs nothing; the live provider is priced per token.")
