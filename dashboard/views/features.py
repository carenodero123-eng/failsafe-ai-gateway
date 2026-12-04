"""Feature tests: one card per building block, each with a live check."""

from __future__ import annotations

import os

import streamlit as st

from dashboard import animation, testing, ui
from dashboard.client import ApiClient, DashboardApiError
from dashboard.examples import DEFAULT_EXAMPLES
from dashboard.formatting import format_ms, format_usd

LIVE_KEY = "feature_live"
AUTO_KEY = "feature_auto"
MESSAGE = DEFAULT_EXAMPLES[2][1]  # an ordinary help-desk message (Outlook)


def _result(outcome: str, detail: str, rows: list[tuple[str, str]], stages=None) -> dict:
    return {"result": outcome, "detail": detail, "rows": rows, "stages": stages}


def _body(probe: testing.Probe) -> dict:
    return probe.payload if isinstance(probe.payload, dict) else {}


def _error(body: dict) -> str:
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    return str(error.get("message") or error.get("code") or "")


def _route(kind: str, probe: testing.Probe):
    return animation.route_stages(kind, probe.status_code, _body(probe))


def _no_simulator() -> dict:
    return _result(
        "skip",
        "The fault simulator is not switched on for this gateway (FAULT_SIMULATOR_ENABLED).",
        [],
    )


def _live_check(key: str, client: ApiClient, providers: set[str]) -> dict:
    label = animation.provider_label
    if key == "fake":
        probe = client.generate("Hello from the feature test.", provider="fake", max_tokens=40)
        body = _body(probe)
        ok = probe.status_code == 200 and body.get("provider") == "fake"
        return _result(
            "pass" if ok else "fail",
            "The offline provider answered." if ok else f"HTTP {probe.status_code}: {_error(body)}",
            [("Answer", str(body.get("content", ""))[:120]), ("Time", format_ms(probe.elapsed_ms)),
             ("Cost", format_usd(float(body.get("cost_usd") or 0)))],
            _route("generate", probe),
        )

    if key == "live":
        if "openai" not in providers:
            return _result("skip", "No Groq key is configured on this gateway, so the live provider is off.", [])
        probe = client.generate("Reply with exactly: The AI gateway is online.", provider="openai", max_tokens=64)
        body = _body(probe)
        ok = probe.status_code == 200 and body.get("provider") == "openai" and not body.get("fallback_used")
        if ok:
            detail = "The real model answered."
        elif body.get("fallback_used"):
            detail = (f"Groq failed ({animation.REASONS.get(str(body.get('fallback_reason')), body.get('fallback_reason'))}); "
                      "the backup answered instead.")
        else:
            detail = f"HTTP {probe.status_code}: {_error(body)}"
        return _result(
            "pass" if ok else "fail",
            detail,
            [("Model", str(body.get("model") or "")), ("Answer", str(body.get("content", ""))[:120]),
             ("Time", format_ms(probe.elapsed_ms))],
            _route("generate", probe),
        )

    if key in {"timeout", "retries", "fallback"}:
        if "faults" not in providers:
            return _no_simulator()
        # Each check starts from a closed circuit, so an earlier check (the
        # timeout one opens the simulator's circuit) cannot affect the next.
        client.reset_circuits()

    if key == "timeout":
        settings = client.runtime_status()["effective"]
        probe = client.summarize_message(MESSAGE, provider="faults", model="timeout")
        body = _body(probe)
        ok = probe.status_code == 200 and body.get("fallback_reason") == "provider_timeout"
        return _result(
            "pass" if ok else "fail",
            f"The hanging provider was cut off after {settings['timeout_seconds']:g} s per attempt; "
            f"the backup answered." if ok else f"Unexpected result (HTTP {probe.status_code}).",
            [("Deadline per attempt", f"{settings['timeout_seconds']:g} s"),
             ("Attempts", str(settings["max_attempts"])), ("Total time", format_ms(probe.elapsed_ms)),
             ("Answered by", label(body.get("provider")))],
            _route("helpdesk", probe),
        )

    if key == "retries":
        probe = client.summarize_message(MESSAGE, provider="faults", model="flaky")
        body = _body(probe)
        ok = probe.status_code == 200 and body.get("provider") == "faults" and int(body.get("retry_count") or 0) >= 1
        detail = "Failed once, retried once, then answered." if ok else (
            "The simulator's circuit is open from an earlier demo: reset it in Failure scenarios."
            if body.get("fallback_reason") == "provider_circuit_open"
            else f"Unexpected result (HTTP {probe.status_code}).")
        return _result(
            "pass" if ok else "fail",
            detail,
            [("Retries", str(body.get("retry_count"))), ("Answered by", label(body.get("provider"))),
             ("Time", format_ms(probe.elapsed_ms))],
            _route("helpdesk", probe),
        )

    if key == "fallback":
        probe = client.summarize_message(MESSAGE, provider="faults", model="bad-output")
        body = _body(probe)
        ok = probe.status_code == 200 and body.get("extraction") == "deterministic"
        summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
        return _result(
            "pass" if ok else "fail",
            "The AI answered nonsense; the rules filled the ticket from the message." if ok
            else f"Unexpected result (HTTP {probe.status_code}).",
            [("Category", str(summary.get("category"))), ("Priority", str(summary.get("priority"))),
             ("Left empty", ", ".join(body.get("missing_fields") or []) or "none")],
            _route("helpdesk", probe),
        )

    if key == "budget":
        budget = client.operational_settings()["budget"]
        enabled = bool(budget["enforcement_enabled"])
        return _result(
            "pass" if enabled else "skip",
            "Every call is checked against these limits before it is made." if enabled
            else "Budget enforcement is switched off.",
            [("Per request", format_usd(float(budget["per_request_usd"]))),
             ("Per day", format_usd(float(budget["daily_usd"]))),
             ("Spent today", format_usd(float(budget["spent_today_usd"])))],
        )
    raise KeyError(key)


def _local_tests() -> bool:
    flag = os.environ.get("DASHBOARD_LOCAL_TESTS", "true").strip().lower()
    return flag not in {"0", "false", "no", "off"} and testing.tests_available()


def _run_live(keys: list[str]) -> None:
    results = st.session_state.setdefault(LIVE_KEY, {})
    with ui.api_client() as client:
        try:
            providers = {p.name for p in client.providers()}
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
        for key in keys:
            try:
                results[key] = _live_check(key, client, providers)
            except DashboardApiError as error:
                results[key] = _result("fail", error.message, [])


def _run_automated(key: str) -> None:
    feature = testing.FEATURES_BY_KEY[key]
    with st.spinner(f"Running the automated tests for {feature.title}…"):
        run = testing.run_features([key])
    cases = testing.cases_for(feature.nodes, run.cases)
    passed = sum(1 for case in cases if case.outcome == "passed")
    st.session_state.setdefault(AUTO_KEY, {})[key] = {
        "result": "pass" if cases and passed == len(cases) else "fail",
        "detail": f"{passed} of {len(cases)} automated tests passed",
    }


WORDS = {"pass": ("passed", "ok"), "fail": ("failed", "bad"), "skip": ("not available", "warn")}


def render_features() -> None:
    ui.page_header(
        "Feature tests",
        "The six building blocks. Each card checks the feature live on the running "
        "gateway; its automated tests run on GitHub for every change.",
    )
    ui.require_api()
    local = _local_tests()
    if st.button("Run all live checks", type="primary", key="feat_live_all"):
        with st.spinner("Checking all six features (the timeout check takes longest)…"):
            _run_live([f.key for f in testing.FEATURES])

    live = st.session_state.get(LIVE_KEY, {})
    auto = st.session_state.get(AUTO_KEY, {})
    cols = st.columns(2)
    for index, feature in enumerate(testing.FEATURES):
        with cols[index % 2].container(border=True):
            st.markdown(f"**{index + 1}. {feature.title}**")
            st.caption(feature.meaning)
            result = live.get(feature.key)
            badges = []
            if result:
                word, tone = WORDS[result["result"]]
                badges.append((f"Live: {word}", tone))
            if feature.key in auto:
                word, tone = WORDS[auto[feature.key]["result"]]
                badges.append((f"Automated: {word}", tone))
            if badges:
                ui.tags(badges)
            st.markdown(f"<small><b>Live check:</b> {feature.live}</small>", unsafe_allow_html=True)
            buttons = st.columns(2)
            if buttons[0].button("Run live check", key=f"feat_live_{feature.key}", width="stretch"):
                with st.spinner("Checking…"):
                    _run_live([feature.key])
                st.rerun()
            if local:
                if buttons[1].button("Run automated tests", key=f"feat_auto_{feature.key}", width="stretch"):
                    _run_automated(feature.key)
                    st.rerun()
            else:
                buttons[1].caption("Automated tests: see Test suites (GitHub).")
            if result:
                st.markdown(result["detail"])
                if result["rows"]:
                    st.dataframe([{"What": k, "Value": v} for k, v in result["rows"]],
                                 hide_index=True, width="stretch")
                if result["stages"]:
                    with st.expander("See the route"):
                        st.iframe(animation.route_html(result["stages"]), height=210)
            if feature.key in auto:
                st.caption(auto[feature.key]["detail"])
