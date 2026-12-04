"""Live tests: the real AI provider, tested from the browser.

This is the browser version of the old "3 - LIVE TESTING" PowerShell window.
The live provider only exists when the API was started with a Groq key
(``start-all.ps1`` asks for it). The key stays inside the API process; the
dashboard never sees it.
"""

from __future__ import annotations

import streamlit as st

from dashboard import testing, ui
from dashboard.client import ApiClient, DashboardApiError
from dashboard.formatting import format_ms, format_usd
from dashboard.views.lab import DEFAULT_MESSAGE, SAMPLE_MESSAGES

LIVE_PROVIDER = "openai"
RESULTS_KEY = "live_test_results"


def _payload(probe) -> dict:
    return probe.payload if isinstance(probe.payload, dict) else {}


def _proof(body: dict) -> tuple[bool, str]:
    tried = body.get("providers_tried") or []
    real = (
        body.get("provider") == LIVE_PROVIDER
        and tried == [LIVE_PROVIDER]
        and body.get("fallback_used") is False
    )
    return real, (
        "Answered by the real model: only the live provider was tried and no "
        "fallback was used."
        if real
        else f"Not proven real: providers tried = {tried}, fallback = {body.get('fallback_used')}."
    )


def _run_tests(client: ApiClient, model: str | None) -> list[dict]:
    results: list[dict] = []

    # 1. Health: an authenticated call to the provider proves the key works.
    try:
        health = client.provider_health(LIVE_PROVIDER)
        results.append(
            {
                "Test": "1. Provider health",
                "Result": "pass" if health.status == "healthy" else "fail",
                "What it proves": "The Groq key is valid and the provider is reachable.",
                "Detail": f"status = {health.status}, circuit = "
                f"{health.circuit.state if health.circuit else 'n/a'}",
                "Latency": format_ms(health.latency_ms),
                "Tokens": "—",
                "Cost": "—",
            }
        )
    except DashboardApiError as error:
        results.append(
            {
                "Test": "1. Provider health",
                "Result": "fail",
                "What it proves": "The Groq key is valid and the provider is reachable.",
                "Detail": error.message,
                "Latency": "—",
                "Tokens": "—",
                "Cost": "—",
            }
        )

    # 2. Text generation through the real model.
    probe = client.generate(
        "Reply with exactly this sentence: The AI gateway is online.",
        provider=LIVE_PROVIDER,
        model=model,
        max_tokens=256,
    )
    body = _payload(probe)
    real, why = _proof(body)
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    results.append(
        {
            "Test": "2. Text generation",
            "Result": "pass" if probe.status_code == 200 and real else "fail",
            "What it proves": "A real answer comes back through the gateway.",
            "Detail": (
                f"“{str(body.get('content', '')).strip()[:120]}” · {why}"
                if probe.status_code == 200
                else f"HTTP {probe.status_code}: {error.get('code')} {error.get('message', '')}"
            ),
            "Latency": format_ms(probe.elapsed_ms),
            "Tokens": str(usage.get("total_tokens", "—")),
            "Cost": format_usd(float(body.get("cost_usd") or 0)),
        }
    )

    # 3. The AI feature: a help-desk message turned into a ticket by the real model.
    probe = client.summarize_message(
        SAMPLE_MESSAGES[DEFAULT_MESSAGE],
        provider=LIVE_PROVIDER,
        model=model,
    )
    body = _payload(probe)
    real, why = _proof(body)
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    extraction = body.get("extraction")
    results.append(
        {
            "Test": "3. Help-desk message → ticket",
            "Result": "pass" if probe.status_code == 200 and real else "fail",
            "What it proves": "The AI feature works end to end on the real model.",
            "Detail": (
                f"extraction = {extraction}"
                + (
                    " (the model's JSON was valid and accepted)"
                    if extraction == "provider"
                    else f" (model output unusable: {body.get('extraction_reason')}, "
                    "rules filled the fields)"
                )
                + f" · missing = {len(body.get('missing_fields') or [])} · {why}"
                if probe.status_code == 200
                else f"HTTP {probe.status_code}: {error.get('code')} {error.get('message', '')}"
            ),
            "Latency": format_ms(probe.elapsed_ms),
            "Tokens": str(body.get("total_tokens", "—")),
            "Cost": format_usd(float(body.get("cost_usd") or 0)),
        }
    )
    return results


def render_live_tests() -> None:
    ui.require_api()
    ui.hero(
        "Test lab",
        "Live tests (real AI model)",
        "Send requests to the real AI provider (Groq) through the gateway and "
        "prove the answers are real: only the live provider is tried and no "
        "fallback is used. This replaces the old live-testing PowerShell window.",
    )
    with ui.api_client() as client:
        try:
            providers = client.providers()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    live = next((item for item in providers if item.name == LIVE_PROVIDER), None)

    if live is None:
        st.error("Live mode is OFF: the API was started without a Groq key.")
        ui.card(
            "How to switch live mode on",
            "The live provider only exists when the API starts with your Groq key. "
            "The key stays inside the API window; this dashboard never sees it.",
            accent="violet",
            labels=[
                ("Step 1", "Close the open FailSafe AI Gateway windows (server and dashboard)."),
                ("Step 2", "In PowerShell, in the project folder, run: .\\start-all.ps1"),
                ("Step 3", "When it asks, paste your Groq API key (typing is hidden) "
                 "and press Enter."),
                ("Step 4", "Come back to Test lab → Live tests and press "
                 "“Run live tests”."),
            ],
        )
        st.caption(
            "Without a key you can still test everything else: the fake provider, "
            "failure scenarios, test suites and the load test all work offline."
        )
        st.button("Run live tests", type="primary", disabled=True, key="live_run_disabled")
        return

    ui.pills([("Live mode is ON", "green"), (f"{live.display_name}", "violet")])
    columns = st.columns([2, 1])
    model = columns[0].selectbox(
        "Model",
        live.models,
        index=live.models.index(live.default_model) if live.default_model in live.models else 0,
        key="live_model",
    )
    with columns[1]:
        st.write("")
        run = st.button("Run live tests", type="primary", key="live_run", width="stretch")
    st.caption(
        "Three real requests: provider health, a short text generation and a "
        "help-desk message turned into a ticket. Each one is a real, billable call (the Groq free "
        "tier costs nothing)."
    )

    if run:
        with st.spinner("Calling the real model through the gateway…"), ui.api_client() as client:
            try:
                results = _run_tests(client, model)
            except DashboardApiError as error:
                ui.render_api_error(error)
                results = []
        if results:
            st.session_state[RESULTS_KEY] = results
            stamp = testing.now_text()
            testing.append_records(
                "feature_tests",
                [
                    {
                        "time_utc": stamp,
                        "feature": f"Live tests · {row['Test']}",
                        "check": "live",
                        "result": row["Result"],
                        "detail": row["Detail"],
                    }
                    for row in results
                ],
            )

    results = st.session_state.get(RESULTS_KEY)
    if results:
        passed = sum(1 for row in results if row["Result"] == "pass")
        row = st.columns(3)
        row[0].metric("Live tests passed", f"{passed} / {len(results)}", border=True)
        row[1].metric("Model", model, border=True)
        row[2].metric("Fallback used", "no" if passed == len(results) else "check details", border=True)
        st.dataframe(
            [{**item, "Result": ui.status_badge(item["Result"])} for item in results],
            hide_index=True,
            width="stretch",
        )
        st.info(
            "How we know the answers are real: the gateway reports which providers it "
            "tried. A real answer shows only “openai” (the Groq adapter) and "
            "fallback = no, so it cannot have come from the fake provider."
        )
