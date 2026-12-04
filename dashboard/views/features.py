"""Feature tests: fake, live, timeouts, retries, budget and fallback, one card each."""

from __future__ import annotations

import streamlit as st

from dashboard import testing, ui
from dashboard.client import ApiClient, DashboardApiError
from dashboard.formatting import format_ms, format_usd
from dashboard.views.lab import DEFAULT_MESSAGE, SAMPLE_MESSAGES, _render_run, _run_live

LIVE_KEY = "feature_live_results"
AUTO_KEY = "feature_auto_results"
CASES_KEY = "feature_auto_cases"


def _payload(probe) -> dict:
    return probe.payload if isinstance(probe.payload, dict) else {}


def _result(result: str, detail: str, evidence: list[tuple[str, str]]) -> dict:
    return {"result": result, "detail": detail, "evidence": evidence}


def _settings(client: ApiClient) -> dict:
    return client.operational_settings()


def _live_check(key: str, client: ApiClient, provider_names: list[str]) -> dict:
    """Run one feature's live check against the running service."""

    if key == "fake":
        probe = client.generate(
            "Hello from the dashboard feature test.", provider="fake", max_tokens=64
        )
        body = _payload(probe)
        ok = probe.status_code == 200 and body.get("provider") == "fake"
        return _result(
            "pass" if ok else "fail",
            f"HTTP {probe.status_code}: answered by {body.get('provider')}",
            [
                ("HTTP status", str(probe.status_code)),
                ("Answered by", f"{body.get('provider')} ({body.get('model')})"),
                ("Provider latency", format_ms(float(body.get("latency_ms") or 0))),
                ("Round trip", format_ms(probe.elapsed_ms)),
                ("Cost", format_usd(float(body.get("cost_usd") or 0))),
                ("Answer", str(body.get("content", ""))[:160]),
            ],
        )

    if key == "live":
        if "openai" not in provider_names:
            return _result(
                "skip",
                "The live provider is not enabled in this run.",
                [
                    (
                        "How to enable",
                        "Close the windows and run .\\start-all.ps1, then paste your Groq "
                        "key when asked. Full steps: Test lab → Live tests (real AI).",
                    )
                ],
            )
        probe = client.generate(
            "Reply with exactly this sentence: The AI gateway is online.",
            provider="openai",
            max_tokens=256,
        )
        body = _payload(probe)
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        ok = (
            probe.status_code == 200
            and body.get("provider") == "openai"
            and body.get("fallback_used") is False
        )
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        return _result(
            "pass" if ok else "fail",
            f"HTTP {probe.status_code}: "
            + (f"answered by {body.get('provider')}" if ok else str(error.get("code", "failed"))),
            [
                ("HTTP status", str(probe.status_code)),
                ("Answered by", f"{body.get('provider')} ({body.get('model')})"),
                ("Providers tried", " → ".join(body.get("providers_tried") or []) or "—"),
                ("Fallback used", "yes" if body.get("fallback_used") else "no"),
                ("Round trip", format_ms(probe.elapsed_ms)),
                ("Tokens", str(usage.get("total_tokens", "—"))),
                ("Cost", format_usd(float(body.get("cost_usd") or 0))),
                ("Answer", str(body.get("content", error.get("message", "")))[:200]),
            ],
        )

    if key == "fallback":
        probe = client.summarize_message(SAMPLE_MESSAGES[DEFAULT_MESSAGE], provider="fake")
        body = _payload(probe)
        summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
        filled = [name for name, value in summary.items() if value is not None]
        ok = probe.status_code == 200 and body.get("extraction") == "deterministic"
        return _result(
            "pass" if ok else "fail",
            f"extraction = {body.get('extraction')} (reason: {body.get('extraction_reason')})",
            [
                ("HTTP status", str(probe.status_code)),
                ("Extraction mode", str(body.get("extraction"))),
                ("Why the fallback ran", str(body.get("extraction_reason"))),
                ("Fields filled by rules", ", ".join(filled) or "none"),
                ("Missing (left empty, not invented)", ", ".join(body.get("missing_fields") or []) or "none"),
                ("Category", str(summary.get("category"))),
                ("Priority", str(summary.get("priority"))),
                ("Suggested action", str(summary.get("suggested_action"))),
            ],
        )

    settings = _settings(client)
    reliability = settings["reliability"]
    if key == "timeout":
        timeout = float(reliability["timeout_seconds"])
        attempts = int(reliability["max_attempts"])
        return _result(
            "pass" if timeout > 0 else "fail",
            f"Every provider call is cut off after {timeout:g} s.",
            [
                ("Deadline per attempt", f"{timeout:g} s"),
                ("Attempts per provider", str(attempts)),
                ("Worst case before fallback", f"{timeout * attempts:g} s per provider"),
                ("Fallback provider", str(reliability.get("fallback_provider") or "none")),
            ],
        )

    if key == "retries":
        retries_24h = "n/a"
        try:
            report = client.monitoring_summary(window="24h")
            retries_24h = str(report.totals.retry_count)
        except DashboardApiError:
            pass
        attempts = int(reliability["max_attempts"])
        return _result(
            "pass" if attempts >= 1 else "fail",
            f"Up to {attempts} attempts per provider with exponential backoff.",
            [
                ("Attempts per provider", str(attempts)),
                ("First wait", f"{reliability['backoff_base_seconds']:g} s"),
                ("Longest wait", f"{reliability['backoff_max_seconds']:g} s"),
                ("Random jitter", f"± {reliability['jitter_seconds']:g} s"),
                ("Circuit opens after", f"{reliability['circuit_failure_threshold']} failures"),
                ("Retries recorded (24 h)", retries_24h),
            ],
        )

    if key == "budget":
        budget = settings["budget"]
        enabled = bool(budget["enforcement_enabled"])
        return _result(
            "pass" if enabled else "skip",
            "Budget enforcement is on." if enabled else "Budget enforcement is switched off.",
            [
                ("Per request limit", format_usd(float(budget["per_request_usd"]))),
                ("Daily limit", format_usd(float(budget["daily_usd"]))),
                ("Monthly limit", format_usd(float(budget["monthly_usd"]))),
                ("Spent today", format_usd(float(budget["spent_today_usd"]))),
                ("Reserved right now", format_usd(float(budget["reserved_today_usd"]))),
                ("Spent this month", format_usd(float(budget["spent_month_usd"]))),
                ("_daily_fraction", str(float(budget["spent_today_usd"]) / max(float(budget["daily_usd"]), 1e-9))),
            ],
        )
    raise KeyError(key)


def _record(feature: testing.Feature, kind: str, result: str, detail: str) -> None:
    testing.append_records(
        "feature_tests",
        [
            {
                "time_utc": testing.now_text(),
                "feature": feature.title,
                "check": kind,
                "result": result,
                "detail": detail,
            }
        ],
    )


def _run_live_checks(keys: list[str]) -> None:
    results = st.session_state.setdefault(LIVE_KEY, {})
    with ui.api_client() as client:
        try:
            names = [item.name for item in client.providers()]
        except DashboardApiError:
            names = []
        for key in keys:
            feature = testing.FEATURES_BY_KEY[key]
            try:
                outcome = _live_check(key, client, names)
            except DashboardApiError as error:
                outcome = _result("fail", error.message, [("Error", error.code)])
            results[key] = outcome
            _record(feature, "live", outcome["result"], outcome["detail"])


def _run_automated(keys: list[str], area) -> None:
    title = testing.FEATURES_BY_KEY[keys[0]].title if len(keys) == 1 else "all feature tests"
    with area:
        result = _run_live(title, lambda **kw: testing.run_features(keys, **kw))
    auto = st.session_state.setdefault(AUTO_KEY, {})
    cases = st.session_state.setdefault(CASES_KEY, {})
    for key in keys:
        feature = testing.FEATURES_BY_KEY[key]
        found = testing.cases_for(feature.nodes, result.cases)
        outcome = testing.nodes_outcome(feature.nodes, result.cases) or "error"
        passed = sum(1 for case in found if case.outcome == "passed")
        auto[key] = {"result": outcome, "detail": f"{passed}/{len(found)} tests passed"}
        cases[key] = found
        _record(feature, "automated", outcome, auto[key]["detail"])
    st.session_state["feature_last_run"] = result


def _badge(label: str, result: dict | None) -> tuple[str, str]:
    if result is None:
        return (f"{label}: not run", "gray")
    accent = {"pass": "green", "passed": "green", "skip": "amber", "skipped": "amber"}.get(
        result["result"], "coral"
    )
    word = {"pass": "passed", "skip": "skipped", "fail": "failed"}.get(
        result["result"], result["result"]
    )
    return (f"{label}: {word}", accent)


def render_features() -> None:
    ui.hero(
        "Test lab",
        "Feature tests",
        "The six things that make the gateway reliable, each with a live check "
        "against the running service and the automated tests that prove it. "
        "Every result is saved and can be downloaded as Excel from “Stored data”.",
    )
    status = ui.status()
    run_area = st.container()
    top = st.columns([1, 1, 2])
    run_all_auto = top[0].button(
        "Run all automated tests", type="primary", key="feat_auto_all", width="stretch",
        disabled=not testing.tests_available(),
    )
    run_all_live = top[1].button(
        "Run all live checks", key="feat_live_all", width="stretch", disabled=not status.reachable
    )
    if not status.reachable:
        top[2].warning("The API is not running, so live checks are disabled.")
    elif not testing.tests_available():
        top[2].warning("Automated tests are not part of this deployment.")

    keys = [feature.key for feature in testing.FEATURES]
    if run_all_auto:
        _run_automated(keys, run_area)
    if run_all_live:
        _run_live_checks(keys)

    live_results = st.session_state.get(LIVE_KEY, {})
    auto_results = st.session_state.get(AUTO_KEY, {})
    columns = st.columns(2)
    for index, feature in enumerate(testing.FEATURES):
        with columns[index % 2], st.container(border=True):
            ui.band(f"{index + 1}. {feature.title}", feature.accent)
            st.markdown(feature.meaning)
            ui.pills([
                _badge("Live", live_results.get(feature.key)),
                _badge("Automated", auto_results.get(feature.key)),
            ])
            st.caption(f"**Live check:** {feature.live}")
            buttons = st.columns(2)
            live_clicked = buttons[0].button(
                "Run live check",
                key=f"feat_live_{feature.key}",
                width="stretch",
                disabled=not status.reachable,
            )
            count = sum(1 for node in feature.nodes if "::" in node)
            label = f"Run {count} automated tests" if count == len(feature.nodes) else "Run automated tests"
            auto_clicked = buttons[1].button(
                label,
                key=f"feat_auto_{feature.key}",
                width="stretch",
                type="primary",
                disabled=not testing.tests_available(),
            )
            if live_clicked:
                _run_live_checks([feature.key])
                st.rerun()
            if auto_clicked:
                _run_automated([feature.key], run_area)
                st.rerun()

            live = live_results.get(feature.key)
            if live is not None:
                st.markdown(f"**Live result:** {live['detail']}")
                rows = [(k, v) for k, v in live["evidence"] if not k.startswith("_")]
                st.dataframe(
                    [{"What": key, "Value": value} for key, value in rows],
                    hide_index=True,
                    width="stretch",
                )
                fraction = dict(live["evidence"]).get("_daily_fraction")
                if fraction is not None:
                    st.progress(
                        min(float(fraction), 1.0),
                        text=f"Daily budget used: {float(fraction) * 100:.2f}%",
                    )
            auto = auto_results.get(feature.key)
            if auto is not None:
                cases = st.session_state.get(CASES_KEY, {}).get(feature.key, [])
                with st.expander(f"Automated result: {auto['detail']}"):
                    st.dataframe(
                        [
                            {
                                "Result": ui.status_badge(case.outcome),
                                "Test": case.name,
                                "File": case.file,
                                "Time (s)": round(case.duration_s, 3),
                            }
                            for case in cases
                        ],
                        hide_index=True,
                        width="stretch",
                    )

    last = st.session_state.get("feature_last_run")
    if last is not None:
        with st.expander(f"Full output of the last automated run · {last.title}"):
            _render_run(last, key="features")
