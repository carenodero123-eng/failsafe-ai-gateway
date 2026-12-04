"""Test-lab pages: run every kind of project test from the browser."""

from __future__ import annotations

import time
from collections import Counter
from datetime import datetime

import altair as alt
import pandas as pd
import streamlit as st

from dashboard import testing, ui
from dashboard.client import DashboardApiError
from dashboard.formatting import format_ms, format_usd
from dashboard.models import ProviderSummary
from dashboard.testing import Probe

SAMPLE_PROMPTS = {
    "Explain fallback": "In two sentences, explain why a deterministic fallback matters "
    "for an AI feature that a whole department relies on.",
    "Exact sentence": "Reply with exactly this sentence: The AI gateway is online.",
    "Summarise a day": "Summarise in one line: the email server was slow for an hour, two "
    "printers were offline, and the help desk closed 14 tickets.",
    "Custom": "",
}

# Example fault reports from an ordinary office / IT department. The feature
# works on any equipment fault report; these are only sample inputs.
SAMPLE_REPORTS = {
    "Server room (free text)": "Server rack 2 in the main server room shut down twice "
    "overnight. The rack was hot to touch and the cooling fan was making a grinding noise. "
    "IT support restarted it at 06:10 but it shut down again. Needs checking before staff "
    "log in.",
    "Server rack (structured)": "Machine: Server rack 2\nFault: Cooling fan failure caused "
    "overheating\nTemperature: 78 C\nDowntime: 45 minutes\nAction taken: Replaced the cooling "
    "fan and restarted the rack\nSeverity: high",
    "Air conditioning (structured)": "Machine: Air-conditioning unit AC-4\nFault: Compressor "
    "stopped and the office overheated\nTemperature: 31 C\nDowntime: 3 hours\nAction taken: "
    "Reset the compressor and cleaned the filter\nSeverity: medium",
    "Office printer (incomplete)": "The office printer on floor 3 kept jamming this afternoon. "
    "Not sure how long it was out of use. Someone looked at it.",
    "Custom": "",
}

DEFAULT_REPORT = "Server rack (structured)"

OUTCOME_COLORS = alt.Scale(
    domain=["passed", "failed", "error", "skipped"],
    range=[ui.ACCENTS["green"], ui.ACCENTS["coral"], ui.ACCENTS["violet"], ui.ACCENTS["gray"]],
)


def _providers() -> list[ProviderSummary]:
    with ui.api_client() as client:
        try:
            return client.providers()
        except DashboardApiError as error:
            ui.render_api_error(error)
            st.stop()
    return []  # pragma: no cover


def _provider_picker(
    providers: list[ProviderSummary], key: str
) -> tuple[str, str | None]:
    names = [item.name for item in providers]
    default = next((index for index, item in enumerate(providers) if item.is_default), 0)
    columns = st.columns(2)
    name = columns[0].selectbox("Provider", names, index=default, key=f"{key}_provider")
    chosen = next(item for item in providers if item.name == name)
    model = columns[1].selectbox(
        "Model",
        chosen.models,
        index=chosen.models.index(chosen.default_model) if chosen.default_model in chosen.models else 0,
        key=f"{key}_model_{name}",
    )
    return name, model


def _live_hint(providers: list[ProviderSummary]) -> None:
    if not any(item.name != "fake" for item in providers):
        st.caption(
            "Only the offline **fake** provider is registered. To test a real model, "
            "start everything with `.\\start-all.ps1` and paste your Groq key when asked "
            "(see **Test lab → Live tests (real AI)**)."
        )


def _remember(kind: str, provider: str | None, probe: Probe) -> None:
    payload = probe.payload if isinstance(probe.payload, dict) else {}
    history = st.session_state.setdefault("playground_history", [])
    history.insert(
        0,
        {
            "Time": datetime.now().strftime("%H:%M:%S"),
            "Kind": kind,
            "Requested": provider or "default",
            "Answered by": payload.get("provider") or "—",
            "HTTP": probe.status_code,
            "Round trip": format_ms(probe.elapsed_ms),
            "Fallback": "yes" if payload.get("fallback_used") else "no",
            "Cost": format_usd(float(payload.get("cost_usd") or 0)),
        },
    )
    del history[20:]


def _error_box(probe: Probe) -> None:
    payload = probe.payload if isinstance(probe.payload, dict) else {}
    error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    st.error(f"HTTP {probe.status_code} · {error.get('code', 'error')}")
    if error.get("message"):
        st.code(str(error["message"]), language=None, wrap_lines=True)
    explanations = {
        "provider_not_found": "That provider is not registered in the gateway.",
        "provider_invalid_request": "The provider rejected the request (often an unsupported "
        "model). Client errors are never hidden by fallback.",
        "rate_limit_exceeded": "The gateway's own rate limiter stopped this request before "
        "any provider was called.",
        "budget_exceeded": "The budget guard refused the request before any money was spent.",
    }
    if error.get("code") in explanations:
        st.caption(explanations[str(error["code"])])


def _route(payload: dict[str, object]) -> None:
    tried = [str(item) for item in payload.get("providers_tried", []) or []]
    if tried:
        st.markdown("**Route taken through the gateway**")
        ui.flow(["Your request", "Adapter guards", *tried, "Validated result"])


# --------------------------------------------------------------------------
# Playground
# --------------------------------------------------------------------------


def render_playground() -> None:
    ui.require_api()
    ui.hero(
        "Test lab",
        "Playground",
        "Send real requests through the gateway, exactly as a department "
        "application would, and see the answer, the route it took, the latency "
        "and the cost straight away. The Overview updates at the same time.",
    )
    providers = _providers()
    _live_hint(providers)
    generation_tab, fault_tab = st.tabs(["✍️ Text generation", "🛠️ Fault report"])

    with generation_tab:
        provider, model = _provider_picker(providers, "pg")
        preset = st.selectbox("Example prompt", list(SAMPLE_PROMPTS), key="pg_preset")
        prompt = st.text_area(
            "Prompt",
            value=SAMPLE_PROMPTS[preset],
            height=110,
            key=f"pg_prompt_{preset}",
            max_chars=4000,
        )
        columns = st.columns([2, 2, 1])
        temperature = columns[0].slider("Temperature", 0.0, 1.5, 0.2, 0.1, key="pg_temperature")
        max_tokens = columns[1].number_input(
            "Max tokens", min_value=16, max_value=4096, value=256, step=16, key="pg_max_tokens"
        )
        with columns[2]:
            st.write("")
            send = st.button("Send request", type="primary", key="pg_send", width="stretch")
        if send:
            if not prompt.strip():
                st.warning("Type a prompt first.")
            else:
                with st.spinner("Sending through the gateway…"), ui.api_client() as client:
                    try:
                        probe = client.generate(
                            prompt.strip(),
                            provider=provider,
                            model=model,
                            temperature=temperature,
                            max_tokens=int(max_tokens),
                        )
                    except DashboardApiError as error:
                        ui.render_api_error(error)
                        probe = None
                if probe is not None:
                    st.session_state["pg_last"] = probe
                    _remember("generation", provider, probe)
        last = st.session_state.get("pg_last")
        if last is not None:
            _render_generation(last)

    with fault_tab:
        provider, model = _provider_picker(providers, "fr")
        sample = st.selectbox("Example report", list(SAMPLE_REPORTS), key="fr_sample")
        report = st.text_area(
            "Fault report",
            value=SAMPLE_REPORTS[sample],
            height=150,
            key=f"fr_report_{sample}",
            max_chars=8000,
        )
        if st.button("Summarise report", type="primary", key="fr_send"):
            if len(report.strip()) < 10:
                st.warning("A fault report needs at least 10 characters.")
            else:
                with st.spinner("Extracting fields…"), ui.api_client() as client:
                    try:
                        probe = client.summarize_fault(report.strip(), provider=provider, model=model)
                    except DashboardApiError as error:
                        ui.render_api_error(error)
                        probe = None
                if probe is not None:
                    st.session_state["fr_last"] = probe
                    _remember("fault_report", provider, probe)
        last = st.session_state.get("fr_last")
        if last is not None:
            _render_fault(last)

    history = st.session_state.get("playground_history")
    if history:
        st.subheader("This session’s requests")
        st.dataframe(history, width="stretch", hide_index=True)


def _render_generation(probe: Probe) -> None:
    payload = probe.payload if isinstance(probe.payload, dict) else {}
    if probe.status_code != 200:
        _error_box(probe)
        return
    st.success(f"HTTP 200 · answered by **{payload.get('provider')}** ({payload.get('model')})")
    st.code(str(payload.get("content", "")), language=None, wrap_lines=True)
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    row = st.columns(3)
    row[0].metric("Provider latency", format_ms(float(payload.get("latency_ms") or 0)), border=True)
    row[1].metric("Round trip", format_ms(probe.elapsed_ms), border=True)
    row[2].metric("Tokens", str(usage.get("total_tokens", 0)), border=True)
    row = st.columns(3)
    row[0].metric("Cost", format_usd(float(payload.get("cost_usd") or 0)), border=True)
    row[1].metric("Retries", str(payload.get("retry_count", 0)), border=True)
    row[2].metric("Fallback", "yes" if payload.get("fallback_used") else "no", border=True)
    _route(payload)
    with st.expander("Full JSON response"):
        st.json(payload)


def _render_fault(probe: Probe) -> None:
    payload = probe.payload if isinstance(probe.payload, dict) else {}
    if probe.status_code != 200:
        _error_box(probe)
        return
    extraction = payload.get("extraction")
    ui.pills(
        [
            (f"extraction: {extraction}", "teal" if extraction == "provider" else "amber"),
            (f"provider: {payload.get('provider')}", "blue"),
            (f"missing fields: {len(payload.get('missing_fields') or [])}", "violet"),
        ]
    )
    if extraction == "deterministic":
        st.caption(
            "The AI answer was unusable or unavailable, so the rule-based extractor "
            f"filled the fields (reason: {payload.get('extraction_reason')})."
        )
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    st.dataframe(
        [
            {"Field": key.replace("_", " "), "Value": "—" if value is None else str(value)}
            for key, value in summary.items()
        ],
        width="stretch",
        hide_index=True,
    )
    row = st.columns(4)
    row[0].metric("Round trip", format_ms(probe.elapsed_ms), border=True)
    row[1].metric("Tokens", str(payload.get("total_tokens", 0)), border=True)
    row[2].metric("Cost", format_usd(float(payload.get("cost_usd") or 0)), border=True)
    row[3].metric("Fallback", "yes" if payload.get("fallback_used") else "no", border=True)
    _route(payload)
    with st.expander("Full JSON response"):
        st.json(payload)


# --------------------------------------------------------------------------
# Running pytest from the page
# --------------------------------------------------------------------------


def _tests_unavailable() -> bool:
    if testing.tests_available():
        return False
    st.warning(
        "The automated test suite is not part of this deployment (for example, "
        "the Docker image ships without tests). Run the dashboard from the "
        "project folder to use this page."
    )
    return True


def _run_live(title: str, runner) -> testing.RunResult:
    """Run tests while streaming progress and console output into the page."""

    lines: list[str] = []
    last_draw = 0.0
    with st.status(f"Running {title}…", expanded=True) as status:
        progress = st.progress(0, text="Starting…")
        console = st.empty()

        def on_step(index: int, step: testing.Step) -> None:
            progress.progress(0, text=f"Step {index + 1}: {step.label}")

        def on_line(line: str) -> None:
            nonlocal last_draw
            lines.append(line)
            percent = testing.progress_from_line(line)
            if percent is not None:
                progress.progress(min(percent, 100), text=f"{percent}% complete")
            now = time.perf_counter()
            if now - last_draw > 0.25:
                console.code("\n".join(lines[-18:]), language=None)
                last_draw = now

        result = runner(on_line=on_line, on_step=on_step)
        console.code("\n".join(lines[-18:]), language=None)
        counts = result.counts()
        label = (
            f"{title}: {counts['passed']} passed, {counts['failed'] + counts['error']} failed, "
            f"{counts['skipped']} skipped in {result.duration_s:.1f} s"
        )
        status.update(label=label, state="complete" if result.passed else "error", expanded=False)
    testing.save_run(result)
    return result


def _render_run(result: testing.RunResult, *, key: str) -> None:
    counts = result.counts()
    row = st.columns(5)
    row[0].metric("Result", "PASS" if result.passed else "FAIL", border=True)
    row[1].metric("Passed", str(counts["passed"]), border=True)
    row[2].metric("Failed", str(counts["failed"] + counts["error"]), border=True)
    row[3].metric("Skipped", str(counts["skipped"]), border=True)
    row[4].metric("Duration", f"{result.duration_s:.1f} s", border=True)
    if len(result.steps) > 1 or not result.cases:
        st.dataframe(
            [
                {
                    "Step": step.label,
                    "Result": ui.status_badge("passed" if step.exit_code == 0 else "failed"),
                    "Tests": len(step.cases) or "—",
                    "Duration (s)": round(step.duration_s, 2),
                }
                for step in result.steps
            ],
            width="stretch",
            hide_index=True,
        )
    cases = result.cases
    if cases:
        frame = pd.DataFrame(
            [{"file": case.file.removeprefix("tests/"), "outcome": case.outcome} for case in cases]
        )
        grouped = frame.groupby(["file", "outcome"]).size().reset_index(name="tests")
        chart = (
            alt.Chart(grouped)
            .mark_bar()
            .encode(
                y=alt.Y("file:N", sort="-x", title=None, axis=alt.Axis(labelLimit=320)),
                x=alt.X("tests:Q", title="Tests"),
                color=alt.Color("outcome:N", scale=OUTCOME_COLORS),
                tooltip=["file", "outcome", "tests"],
            )
            .properties(height=max(120, 36 * grouped["file"].nunique()))
        )
        st.altair_chart(chart, width="stretch")
        failures_only = st.toggle("Show failures only", key=f"{key}_failures")
        shown = [case for case in cases if case.outcome in {"failed", "error"}] if failures_only else cases
        st.dataframe(
            [
                {
                    "Result": ui.status_badge(case.outcome),
                    "Test": case.name,
                    "File": case.file,
                    "Time (s)": round(case.duration_s, 3),
                    "Message": case.message,
                }
                for case in shown
            ],
            width="stretch",
            hide_index=True,
        )
    with st.expander("Console output"):
        st.code("\n".join(result.output_tail[-200:]), language=None)


# --------------------------------------------------------------------------
# Failure scenarios
# --------------------------------------------------------------------------


def render_scenarios() -> None:
    ui.hero(
        "Test lab",
        "Failure scenario lab",
        "Break the system on purpose. Each scenario runs the real application "
        "with a fault injected at the provider boundary and checks that the "
        "adapter recovers the way it should. No real provider is called.",
    )
    if _tests_unavailable():
        return
    results: dict[str, str] = st.session_state.setdefault("scenario_results", {})
    runner_area = st.container()
    top = st.columns([1, 3])
    run_all = top[0].button("Run all scenarios", type="primary", key="scenario_run_all", width="stretch")
    done = Counter(results.values())
    top[1].caption(
        f"{len(testing.SCENARIOS)} scenarios · "
        f"{done['passed']} passed · {done['failed']} failed in this session"
    )

    to_run: list[str] = [scenario.key for scenario in testing.SCENARIOS] if run_all else []
    categories: dict[str, list[testing.Scenario]] = {}
    for scenario in testing.SCENARIOS:
        categories.setdefault(scenario.category, []).append(scenario)
    for category, scenarios in categories.items():
        st.subheader(category)
        columns = st.columns(2)
        for index, scenario in enumerate(scenarios):
            with columns[index % 2], st.container(border=True):
                outcome = results.get(scenario.key)
                head = st.columns([3, 1])
                head[0].markdown(f"**{scenario.title}**")
                if outcome:
                    head[1].markdown(ui.status_badge(outcome))
                st.markdown(f"**Inject:** {scenario.injected}")
                st.markdown(f"**Expect:** {scenario.expected}")
                st.caption(f"Why it matters: {scenario.why}")
                whole_files = any("::" not in node for node in scenario.nodes)
                count = len(scenario.nodes)
                if st.button(
                    "Run tests" if whole_files else f"Run ({count} test{'s' if count != 1 else ''})",
                    key=f"scenario_run_{scenario.key}",
                ):
                    to_run = [scenario.key]

    if to_run:
        title = (
            testing.SCENARIOS_BY_KEY[to_run[0]].title if len(to_run) == 1 else "all scenarios"
        )
        with runner_area:
            result = _run_live(title, lambda **kw: testing.run_scenarios(to_run, **kw))
            for key in to_run:
                outcome = testing.scenario_outcome(testing.SCENARIOS_BY_KEY[key], result.cases)
                if outcome is not None:
                    results[key] = outcome
            st.session_state["scenario_last"] = result
        st.rerun()

    last = st.session_state.get("scenario_last")
    if last is not None:
        with runner_area, st.expander(f"Last run: {last.title}", expanded=True):
            _render_run(last, key="scenario")


# --------------------------------------------------------------------------
# Test suites
# --------------------------------------------------------------------------


def render_suites() -> None:
    ui.hero(
        "Test lab",
        "Automated test suites",
        "Run the project’s pytest suites from here instead of the command "
        "prompt, watch them progress live, and keep a history of every run. "
        "“CI quality gate” runs the same checks as GitHub Actions.",
    )
    if _tests_unavailable():
        return
    options = [suite.key for suite in testing.SUITES]
    titles = {suite.key: f"{suite.title} · {suite.module_tag}" for suite in testing.SUITES}
    selected = st.multiselect(
        "Suites to run",
        options,
        default=["fault_matrix"],
        format_func=lambda key: titles[key],
        key="suites_selected",
    )
    with st.expander("What does each suite cover?", expanded=False):
        st.dataframe(
            [
                {
                    "Suite": suite.title,
                    "Module": suite.module_tag,
                    "Covers": suite.description,
                    "Steps": len(suite.steps),
                }
                for suite in testing.SUITES
            ],
            width="stretch",
            hide_index=True,
        )
    run = st.button("Run selected suites", type="primary", key="suites_run", disabled=not selected)
    if run and selected:
        steps = [step for key in selected for step in testing.SUITES_BY_KEY[key].steps]
        title = testing.SUITES_BY_KEY[selected[0]].title if len(selected) == 1 else f"{len(selected)} suites"
        st.session_state["suites_last"] = _run_live(
            title, lambda **kw: testing.run_steps(title, steps, **kw)
        )
    last = st.session_state.get("suites_last")
    if last is not None:
        st.subheader(f"Last run · {last.title}")
        _render_run(last, key="suites")

    history = testing.load_history()
    if history:
        st.subheader("Run history")
        st.caption("Latest 25 shown. All runs are kept in data/dashboard_test_runs.json and in the Excel export.")
        st.dataframe(
            [
                {
                    "Started (UTC)": item.get("started_at"),
                    "Run": item.get("title"),
                    "Result": ui.status_badge(str(item.get("result"))),
                    "Passed": item.get("passed"),
                    "Failed": int(item.get("failed") or 0) + int(item.get("error") or 0),
                    "Skipped": item.get("skipped"),
                    "Duration (s)": item.get("duration_s"),
                }
                for item in history[:25]
            ],
            width="stretch",
            hide_index=True,
        )


# --------------------------------------------------------------------------
# Load test
# --------------------------------------------------------------------------


def render_load_test() -> None:
    ui.require_api()
    ui.hero(
        "Test lab",
        "Load test",
        "Fire a burst of requests in parallel and watch latency, success rate "
        "and cost as they come in. Requests above the gateway’s rate limit are "
        "rejected with 429 before reaching any provider. That is the limiter "
        "doing its job.",
    )
    providers = _providers()
    with st.form("load_form"):
        columns = st.columns(4)
        kind = columns[0].selectbox("Request type", ["generation", "fault_report"], key="load_kind")
        names = [item.name for item in providers]
        default = next((i for i, item in enumerate(providers) if item.is_default), 0)
        provider = columns[1].selectbox("Provider", names, index=default, key="load_provider")
        total = columns[2].slider("Requests", 5, 200, 30, 5, key="load_total")
        concurrency = columns[3].slider("In parallel", 1, 20, 5, key="load_concurrency")
        start = st.form_submit_button("Start load test", type="primary")
    st.caption(
        "Default limits: 60 requests per minute per client "
        "(`SECURITY_RATE_LIMIT_REQUESTS`). Real providers cost money: keep "
        "bursts small when the live provider is selected."
    )
    if start:
        run = _run_load(kind, provider, total, concurrency)
        st.session_state["load_last"] = run
        summary = testing.load_summary(run[0], run[1])
        testing.append_records(
            "load_tests",
            [
                {
                    "time_utc": testing.now_text(),
                    "request_type": kind,
                    "provider": provider,
                    "in_parallel": concurrency,
                    **{
                        key: round(value, 3) if isinstance(value, float) else value
                        for key, value in summary.items()
                    },
                }
            ],
        )
    last = st.session_state.get("load_last")
    if last is not None:
        _render_load(*last)


def _run_load(kind: str, provider: str, total: int, concurrency: int):
    samples: list[testing.LoadSample] = []
    progress = st.progress(0, text="Sending…")
    chart = st.empty()
    started = time.perf_counter()
    client_context = ui.api_client()
    client = client_context.__enter__()
    try:

        def send(index: int) -> testing.LoadOutcome:
            if kind == "generation":
                probe = client.generate(f"Load test request {index}", provider=provider, max_tokens=64)
            else:
                probe = client.summarize_fault(
                    SAMPLE_REPORTS[DEFAULT_REPORT], provider=provider
                )
            payload = probe.payload if isinstance(probe.payload, dict) else {}
            return testing.LoadOutcome(
                probe.status_code,
                payload.get("provider"),
                bool(payload.get("fallback_used")),
                float(payload.get("cost_usd") or 0),
            )

        def on_sample(sample: testing.LoadSample) -> None:
            samples.append(sample)
            progress.progress(len(samples) / total, text=f"{len(samples)} / {total} done")
            if len(samples) % max(1, total // 20) == 0 or len(samples) == total:
                chart.altair_chart(_load_chart(samples), width="stretch")

        result = testing.run_load_test(send, total=total, concurrency=concurrency, on_sample=on_sample)
    finally:
        client_context.__exit__(None, None, None)
    elapsed = time.perf_counter() - started
    progress.empty()
    chart.empty()
    return result, elapsed, kind, provider, concurrency


def _load_chart(samples: list[testing.LoadSample]) -> alt.Chart:
    frame = pd.DataFrame(
        [
            {"request": sample.index + 1, "latency_ms": sample.latency_ms, "outcome": sample.outcome}
            for sample in samples
        ]
    )
    return (
        alt.Chart(frame)
        .mark_circle(size=60)
        .encode(
            x=alt.X("request:Q", title="Request #"),
            y=alt.Y("latency_ms:Q", title="Latency (ms)"),
            color=alt.Color(
                "outcome:N",
                scale=alt.Scale(
                    domain=["ok", "rate_limited", "error"],
                    range=[ui.ACCENTS["green"], ui.ACCENTS["amber"], ui.ACCENTS["coral"]],
                ),
            ),
            tooltip=["request", "latency_ms", "outcome"],
        )
        .properties(height=280)
    )


def _render_load(samples, elapsed, kind, provider, concurrency) -> None:
    summary = testing.load_summary(samples, elapsed)
    st.subheader(f"Result · {summary['requests']} {kind} requests to “{provider}”, {concurrency} in parallel")
    row = st.columns(4)
    row[0].metric("Succeeded", f"{summary['ok']} / {summary['requests']}", border=True)
    row[1].metric("Rate limited (429)", str(summary["rate_limited"]), border=True)
    row[2].metric("Errors", str(summary["errors"]), border=True)
    row[3].metric("Fallbacks used", str(summary["fallbacks"]), border=True)
    row = st.columns(4)
    row[0].metric("p50", format_ms(summary["p50_ms"]), border=True)
    row[1].metric("p95", format_ms(summary["p95_ms"]), border=True)
    row[2].metric("p99", format_ms(summary["p99_ms"]), border=True)
    row[3].metric(
        "Requests / second",
        f"{summary['throughput_rps']:.1f}" if summary["throughput_rps"] else "n/a",
        border=True,
    )
    st.caption(
        f"Total estimated cost of this run: {format_usd(float(summary['cost_usd'] or 0))} · "
        f"wall-clock time {elapsed:.1f} s."
    )
    left, right = st.columns(2)
    with left:
        st.markdown("**Latency per request**")
        st.altair_chart(_load_chart(samples), width="stretch")
    with right:
        st.markdown("**Latency distribution (successful requests)**")
        ok = pd.DataFrame([{"latency_ms": s.latency_ms} for s in samples if s.outcome == "ok"])
        if not ok.empty:
            histogram = (
                alt.Chart(ok)
                .mark_bar(color=ui.ACCENTS["blue"])
                .encode(
                    x=alt.X("latency_ms:Q", bin=alt.Bin(maxbins=25), title="Latency (ms)"),
                    y=alt.Y("count():Q", title="Requests"),
                )
                .properties(height=280)
            )
            st.altair_chart(histogram, width="stretch")
        else:
            st.caption("No successful requests to plot.")
    if summary["rate_limited"]:
        st.info(
            f"{summary['rate_limited']} requests were rejected by the gateway’s rate limiter "
            "with HTTP 429, before any provider was contacted, so they cost nothing."
        )


# --------------------------------------------------------------------------
# API contract checks
# --------------------------------------------------------------------------


def render_contracts() -> None:
    ui.require_api()
    ui.hero(
        "Test lab",
        "Live API checks",
        "A black-box check of the running service: health, both business "
        "endpoints, error handling, logging, monitoring and privacy, all over "
        "real HTTP. Use it right before a demo to prove everything is wired up.",
    )
    st.dataframe(
        [{"Check": check.title, "Expectation": check.expectation} for check in testing.CHECKS],
        width="stretch",
        hide_index=True,
    )
    if st.button("Run all checks", type="primary", key="contracts_run"):
        rows: list[testing.CheckResult] = []
        with st.status("Running live checks…", expanded=True) as status, ui.api_client() as client:
            table = st.empty()

            def on_result(result: testing.CheckResult) -> None:
                rows.append(result)
                table.dataframe(_check_rows(rows), width="stretch", hide_index=True)

            try:
                testing.run_contract_checks(client.probe, on_result=on_result)
            except DashboardApiError as error:
                ui.render_api_error(error)
            failed = sum(1 for row in rows if row.outcome == "fail")
            status.update(
                label=f"{len(rows)} checks · {failed} failed",
                state="error" if failed else "complete",
                expanded=False,
            )
        st.session_state["contracts_last"] = rows
        stamp = testing.now_text()
        testing.append_records(
            "live_checks",
            [{"time_utc": stamp, **row.as_row()} for row in rows],
        )
    last = st.session_state.get("contracts_last")
    if last:
        outcomes = Counter(row.outcome for row in last)
        row = st.columns(3)
        row[0].metric("Passed", str(outcomes["pass"]), border=True)
        row[1].metric("Failed", str(outcomes["fail"]), border=True)
        row[2].metric("Skipped", str(outcomes["skip"]), border=True)
        st.dataframe(_check_rows(last), width="stretch", hide_index=True)


def _check_rows(rows: list[testing.CheckResult]) -> list[dict[str, object]]:
    return [
        {
            "Result": ui.status_badge(row.outcome),
            "Check": row.title,
            "Expectation": row.expectation,
            "Detail": row.detail,
            "HTTP": row.status_code,
            "Time (ms)": row.elapsed_ms,
        }
        for row in rows
    ]
