"""Monitor pages: overview, requests, providers, model versions, metrics."""

from __future__ import annotations

from collections import Counter

import altair as alt
import pandas as pd
import streamlit as st

from dashboard import ui
from dashboard.client import ApiClient, DashboardApiError
from dashboard.formatting import (
    format_count,
    format_ms,
    format_percent,
    format_usd,
    format_utc,
)
from dashboard.metrics import counter_rows, parse_metrics, summarize_metrics
from dashboard.models import (
    KindPerformanceSummary,
    MonitoringReport,
    ProviderPerformanceSummary,
    RequestLogItem,
)

WINDOWS = ("15m", "1h", "6h", "24h", "7d", "30d")
KIND_OPTIONS = ("All kinds", "generation", "fault_report")
STATUS_OPTIONS = ("All statuses", "success", "degraded", "error")
RAW_METRICS_DISPLAY_LIMIT = 200_000
STATUS_COLORS = alt.Scale(
    domain=["success", "degraded", "error"],
    range=[ui.ACCENTS["green"], ui.ACCENTS["amber"], ui.ACCENTS["coral"]],
)


def _provider_names(client: ApiClient) -> list[str]:
    try:
        return [provider.name for provider in client.providers()]
    except DashboardApiError:
        return []


def _recent(client: ApiClient, limit: int = 200) -> list[RequestLogItem]:
    try:
        return client.requests(limit=limit).items
    except DashboardApiError:
        return []


def _per_minute(items: list[RequestLogItem]) -> list[int]:
    """Request counts per minute (oldest first) for metric sparklines."""

    counts = Counter(item.occurred_at.strftime("%Y-%m-%d %H:%M") for item in items)
    return [counts[key] for key in sorted(counts)][-30:]


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------


def render_overview() -> None:
    ui.require_api()
    ui.hero(
        "Monitor",
        "Live monitor",
        "Health, latency, cost and reliability for every request that has "
        "passed through the gateway. Turn on live refresh while you run tests "
        "and the numbers update by themselves.",
    )
    with ui.api_client() as client:
        provider_options = ["All providers", *_provider_names(client)]
    columns = st.columns([1, 1, 1, 1])
    window = columns[0].selectbox("Window", WINDOWS, index=3, key="overview_window")
    kind_label = columns[1].selectbox("Request kind", KIND_OPTIONS, key="overview_kind")
    provider_label = columns[2].selectbox(
        "Provider", provider_options, key="overview_provider"
    )
    with columns[3]:
        st.write("")
        live = st.toggle("Live refresh (every 5 s)", key="overview_live")
    kind = None if kind_label == KIND_OPTIONS[0] else kind_label
    provider = None if provider_label == provider_options[0] else provider_label

    if live:
        st.fragment(run_every=5)(_overview_body)(window, kind, provider)
    else:
        _overview_body(window, kind, provider)


def _overview_body(window: str, kind: str | None, provider: str | None) -> None:
    with ui.api_client() as client:
        try:
            report = client.monitoring_summary(window=window, kind=kind, provider=provider)
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
        recent = _recent(client)
    _render_summary(report, recent)


def _render_summary(report: MonitoringReport, recent: list[RequestLogItem]) -> None:
    totals = report.totals
    spark = _per_minute(recent) or None
    row = st.columns(4)
    row[0].metric(
        "Requests",
        format_count(totals.requests),
        border=True,
        chart_data=spark,
        chart_type="bar",
        help="Requests in the selected window. The sparkline shows recent requests per minute.",
    )
    row[1].metric(
        "Accepted rate",
        format_percent(totals.accepted_rate),
        border=True,
        help="Share of requests that returned a validated result (success or degraded).",
    )
    row[2].metric("p50 latency", format_ms(totals.latency.p50_ms), border=True)
    row[3].metric(
        "p95 latency",
        format_ms(totals.latency.p95_ms),
        border=True,
        help="95% of requests were faster than this. Users feel the tail, not the average.",
    )
    row = st.columns(4)
    row[0].metric("Cost / request", format_usd(totals.cost_per_request_usd), border=True)
    row[1].metric(
        "Cost / accepted result",
        format_usd(totals.cost_per_accepted_result_usd),
        border=True,
        help="Total spend, including retries and rejects, divided by validated results.",
    )
    row[2].metric(
        "Provider failure rate", format_percent(totals.provider_failure_rate), border=True
    )
    row[3].metric("Fallback rate", format_percent(totals.fallback_rate), border=True)
    st.caption(
        f"Window {format_utc(report.window_start)} to "
        f"{format_utc(report.window_end)}. Latency sample: "
        f"{format_count(totals.latency.sample_size)} durations"
        + (" (truncated to the newest sample)." if totals.latency.sample_truncated else ".")
    )
    if totals.requests == 0:
        st.info(
            "No requests were recorded in this window. Open **Test lab → "
            "Playground** or **Load test** to send some."
        )
        return

    left, right = st.columns([1, 2])
    with left:
        st.subheader("Outcomes")
        outcome = pd.DataFrame(
            {
                "status": ["success", "degraded", "error"],
                "requests": [totals.successful, totals.degraded, totals.errors],
            }
        )
        donut = (
            alt.Chart(outcome)
            .mark_arc(innerRadius=60, stroke="#FFFFFF", strokeWidth=2)
            .encode(
                theta="requests:Q",
                color=alt.Color("status:N", scale=STATUS_COLORS, legend=alt.Legend(orient="bottom")),
                tooltip=["status", "requests"],
            )
            .properties(height=260)
        )
        st.altair_chart(donut, width="stretch")
    with right:
        st.subheader("Recent requests")
        if recent:
            frame = pd.DataFrame(
                {
                    "time": [item.occurred_at for item in recent],
                    "latency_ms": [item.duration_ms for item in recent],
                    "status": [item.status for item in recent],
                    "provider": [item.provider or "none" for item in recent],
                    "kind": [item.kind for item in recent],
                }
            )
            scatter = (
                alt.Chart(frame)
                .mark_circle(size=70, opacity=0.85)
                .encode(
                    x=alt.X("time:T", title=None),
                    y=alt.Y("latency_ms:Q", title="Latency (ms)"),
                    color=alt.Color("status:N", scale=STATUS_COLORS, legend=None),
                    tooltip=["time:T", "kind", "provider", "status", "latency_ms"],
                )
                .properties(height=260)
            )
            st.altair_chart(scatter, width="stretch")
        else:
            st.caption("Request history is unavailable.")

    providers = [item for item in report.by_provider if item.requests > 0]
    if providers:
        left, right = st.columns(2)
        with left:
            st.subheader("Latency by provider")
            latency = pd.DataFrame(
                [
                    {"provider": item.provider, "percentile": label, "ms": value}
                    for item in providers
                    for label, value in (("p50", item.latency.p50_ms), ("p95", item.latency.p95_ms))
                    if value is not None
                ]
            )
            if not latency.empty:
                chart = (
                    alt.Chart(latency)
                    .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
                    .encode(
                        x=alt.X("provider:N", title=None),
                        xOffset="percentile:N",
                        y=alt.Y("ms:Q", title="Latency (ms)"),
                        color=alt.Color(
                            "percentile:N",
                            scale=alt.Scale(range=[ui.ACCENTS["teal"], ui.ACCENTS["coral"]]),
                        ),
                        tooltip=["provider", "percentile", "ms"],
                    )
                    .properties(height=260)
                )
                st.altair_chart(chart, width="stretch")
        with right:
            st.subheader("Outcomes by provider")
            outcomes = pd.DataFrame(
                [
                    {"provider": item.provider, "outcome": label, "requests": value}
                    for item in providers
                    for label, value in (
                        ("accepted", item.accepted),
                        ("errors", item.errors),
                        ("fallbacks", item.fallback_requests),
                    )
                ]
            )
            chart = (
                alt.Chart(outcomes)
                .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
                .encode(
                    x=alt.X("provider:N", title=None),
                    xOffset="outcome:N",
                    y=alt.Y("requests:Q"),
                    color=alt.Color(
                        "outcome:N",
                        scale=alt.Scale(
                            domain=["accepted", "errors", "fallbacks"],
                            range=[ui.ACCENTS["green"], ui.ACCENTS["coral"], ui.ACCENTS["amber"]],
                        ),
                    ),
                    tooltip=["provider", "outcome", "requests"],
                )
                .properties(height=260)
            )
            st.altair_chart(chart, width="stretch")

    with st.expander("Breakdown tables", expanded=False):
        if report.by_kind:
            st.markdown("**By request kind**")
            st.dataframe(_kind_rows(report.by_kind), width="stretch", hide_index=True)
        if report.by_provider:
            st.markdown("**By provider**")
            st.dataframe(_provider_rows(report.by_provider), width="stretch", hide_index=True)


def _kind_rows(kinds: list[KindPerformanceSummary]) -> list[dict[str, str]]:
    return [
        {
            "Kind": item.kind,
            "Requests": format_count(item.requests),
            "Accepted": format_count(item.accepted),
            "Errors": format_count(item.errors),
            "p50 latency": format_ms(item.latency.p50_ms),
            "p95 latency": format_ms(item.latency.p95_ms),
            "Cost (USD)": format_usd(item.cost_usd),
            "Cost / accepted (USD)": format_usd(item.cost_per_accepted_result_usd),
        }
        for item in kinds
    ]


def _provider_rows(providers: list[ProviderPerformanceSummary]) -> list[dict[str, str]]:
    return [
        {
            "Provider": item.provider,
            "Requests": format_count(item.requests),
            "Accepted": format_count(item.accepted),
            "Provider failures": format_count(item.provider_failures),
            "Fallbacks": format_count(item.fallback_requests),
            "p50 latency": format_ms(item.latency.p50_ms),
            "p95 latency": format_ms(item.latency.p95_ms),
            "Cost (USD)": format_usd(item.cost_usd),
            "Cost / accepted (USD)": format_usd(item.cost_per_accepted_result_usd),
        }
        for item in providers
    ]


# --------------------------------------------------------------------------
# Requests
# --------------------------------------------------------------------------


def render_requests() -> None:
    ui.require_api()
    ui.hero(
        "Monitor",
        "Request history",
        "Every generation and fault-report request, with its outcome, provider "
        "path, latency, tokens and cost. Prompts and report text are never "
        "stored, so they cannot appear here.",
    )
    columns = st.columns(4)
    kind_label = columns[0].selectbox("Request kind", KIND_OPTIONS, key="requests_kind")
    status_label = columns[1].selectbox("Status", STATUS_OPTIONS, key="requests_status")
    limit = columns[2].selectbox("Page size", (25, 50, 100, 200), index=1, key="requests_limit")
    offset = columns[3].number_input(
        "Offset", min_value=0, max_value=1_000_000, value=0, step=25, key="requests_offset"
    )
    with ui.api_client() as client:
        try:
            page = client.requests(
                kind=None if kind_label == KIND_OPTIONS[0] else kind_label,
                status=None if status_label == STATUS_OPTIONS[0] else status_label,
                limit=limit,
                offset=offset,
            )
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    if page.total == 0:
        st.info("No request records match these filters.")
        return
    if not page.items:
        st.info("No records exist at this offset.")
        return
    st.caption(
        f"Showing {page.offset + 1} to {page.offset + len(page.items)} of "
        f"{format_count(page.total)} records. Prompts and completions are "
        "never stored, so they cannot appear here."
    )
    statuses = Counter(item.status for item in page.items)
    row = st.columns(4)
    row[0].metric("On this page", format_count(len(page.items)), border=True)
    row[1].metric("Success", format_count(statuses["success"]), border=True)
    row[2].metric("Degraded", format_count(statuses["degraded"]), border=True)
    row[3].metric("Errors", format_count(statuses["error"]), border=True)
    st.dataframe(
        [
            {
                "Occurred (UTC)": format_utc(item.occurred_at),
                "Status": ui.status_badge(item.status),
                "Kind": item.kind,
                "Provider path": " → ".join(item.providers_tried) or (item.provider or ""),
                "Model": item.model or "",
                "Duration (ms)": round(item.duration_ms, 1),
                "Tokens": item.total_tokens,
                "Cost (USD)": item.cost_usd,
                "Retries": item.retry_count,
                "Fallback": (
                    f"yes ({item.fallback_reason})"
                    if item.fallback_used and item.fallback_reason
                    else ("yes" if item.fallback_used else "no")
                ),
                "HTTP": item.http_status,
                "Error": item.error_code or "",
                "Request ID": item.request_id,
                "Record": item.id,
            }
            for item in page.items
        ],
        width="stretch",
        hide_index=True,
        column_config={
            "Duration (ms)": st.column_config.ProgressColumn(
                "Duration (ms)",
                min_value=0,
                max_value=max(item.duration_ms for item in page.items) or 1,
                format="%.1f",
            ),
            "Cost (USD)": st.column_config.NumberColumn(format="$%.6f"),
        },
    )


# --------------------------------------------------------------------------
# Providers
# --------------------------------------------------------------------------


def render_providers() -> None:
    ui.require_api()
    ui.hero(
        "Monitor",
        "Providers",
        "Every AI provider registered behind the gateway. The "
        "application never talks to these directly; it only talks to the gateway.",
    )
    with ui.api_client() as client:
        try:
            providers = client.providers()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    if not providers:
        st.info("No providers are registered.")
        return
    columns = st.columns(min(len(providers), 3))
    for index, item in enumerate(providers):
        with columns[index % len(columns)]:
            ui.card(
                item.display_name,
                f"Registry key “{item.name}” · {item.kind}"
                + (" · default provider" if item.is_default else ""),
                accent="teal" if item.is_default else "blue",
                labels=[
                    ("Default model", item.default_model),
                    ("Models", ", ".join(item.models)),
                ],
            )
    st.dataframe(
        [
            {
                "Provider": item.name,
                "Display name": item.display_name,
                "Kind": item.kind,
                "Default": "yes" if item.is_default else "no",
                "Default model": item.default_model,
                "Models": ", ".join(item.models),
            }
            for item in providers
        ],
        width="stretch",
        hide_index=True,
    )
    st.subheader("Health check")
    columns = st.columns([2, 1])
    selected = columns[0].selectbox(
        "Provider health", [item.name for item in providers], key="health_provider"
    )
    with columns[1]:
        st.write("")
        clicked = st.button("Check health", key="check_health", width="stretch", type="primary")
    if not clicked:
        st.caption("Health checks call the provider and are only run when requested.")
        return
    with ui.api_client() as client:
        try:
            health = client.provider_health(selected)
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    row = st.columns(3)
    row[0].metric("Provider status", health.status, border=True)
    row[1].metric("Health latency", format_ms(health.latency_ms), border=True)
    row[2].metric(
        "Circuit",
        health.circuit.state if health.circuit is not None else "n/a",
        border=True,
        help="closed = normal · open = provider skipped after repeated failures · "
        "half_open = one trial request allowed",
    )
    if health.circuit is not None:
        st.caption(f"Circuit failures: {format_count(health.circuit.failure_count)}.")
    if health.detail:
        st.text(health.detail)


# --------------------------------------------------------------------------
# Model versions
# --------------------------------------------------------------------------


def render_models() -> None:
    ui.require_api()
    ui.hero(
        "Monitor",
        "Model versions",
        "The reviewed model manifest. Startup fails closed if a configured model "
        "has no entry, and a model change triggers the regression suite in CI.",
    )
    with ui.api_client() as client:
        try:
            catalog = client.model_versions()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    if not catalog.models:
        st.info("The model-version catalog is empty.")
        return
    counts = Counter(item.status for item in catalog.models)
    row = st.columns(4)
    row[0].metric("Tracked releases", format_count(len(catalog.models)), border=True)
    row[1].metric("Active", format_count(counts["active"]), border=True)
    row[2].metric("Deprecated", format_count(counts["deprecated"]), border=True)
    row[3].metric(
        "Configured now",
        format_count(sum(1 for item in catalog.models if item.configured)),
        border=True,
    )
    active = sum(1 for item in catalog.models if item.status == "active")
    st.caption(
        f"{format_count(len(catalog.models))} tracked model releases; "
        f"{format_count(active)} active."
    )
    st.dataframe(
        [
            {
                "Provider": item.provider,
                "Model": item.model,
                "Version": item.version,
                "Status": item.status,
                "Released": item.released_on or "",
                "Configured": "yes" if item.configured else "no",
                "Notes": item.notes or "",
            }
            for item in catalog.models
        ],
        width="stretch",
        hide_index=True,
    )


# --------------------------------------------------------------------------
# Prometheus metrics
# --------------------------------------------------------------------------


def render_metrics() -> None:
    ui.require_api()
    ui.hero(
        "Monitor",
        "Prometheus metrics",
        "Process-local counters exposed for a monitoring platform such as "
        "Prometheus or Grafana. They reset when the API restarts; the Overview "
        "page shows durable totals from the database.",
    )
    with ui.api_client() as client:
        try:
            text = client.prometheus_metrics()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    try:
        samples = parse_metrics(text)
    except ValueError:
        st.error("The metrics response exceeded the dashboard size limit and was not rendered.")
        return
    snapshot = summarize_metrics(samples)
    row = st.columns(4)
    row[0].metric("Process requests", format_count(snapshot.total_requests), border=True)
    row[1].metric("Accepted results", format_count(snapshot.accepted), border=True)
    row[2].metric("Errors", format_count(snapshot.errors), border=True)
    row[3].metric("Provider failures", format_count(snapshot.provider_failures), border=True)
    row = st.columns(4)
    row[0].metric("Fallbacks", format_count(snapshot.fallbacks), border=True)
    row[1].metric("Retries", format_count(snapshot.retries), border=True)
    row[2].metric("Process cost", format_usd(snapshot.cost_usd), border=True)
    row[3].metric("Tokens", format_count(int(round(snapshot.total_tokens))), border=True)
    if snapshot.requests_by_status:
        breakdown = ", ".join(
            f"{status}: {format_count(count)}"
            for status, count in sorted(snapshot.requests_by_status.items())
        )
        st.caption(f"Requests by status: {breakdown}.")
    rows = counter_rows(samples)
    if rows:
        st.dataframe(rows, width="stretch", hide_index=True)
    else:
        st.info("No counter series are available yet.")
    with st.expander("Raw Prometheus exposition"):
        if len(text) > RAW_METRICS_DISPLAY_LIMIT:
            st.code(text[:RAW_METRICS_DISPLAY_LIMIT], language="text", wrap_lines=True)
            st.caption("Raw text was truncated for display.")
        else:
            st.code(text, language="text", wrap_lines=True)
