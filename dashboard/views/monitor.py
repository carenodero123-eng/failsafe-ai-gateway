"""Monitor: what the gateway has been doing, in plain words."""

from __future__ import annotations

import streamlit as st

from dashboard import animation, storage, ui
from dashboard.client import DashboardApiError
from dashboard.formatting import format_ms, format_percent, format_usd, format_utc

PAGE_SIZE = 25
PAGE_KEY = "monitor_page"
WINDOWS = {"Last hour": "1h", "Last 24 hours": "24h", "Last 7 days": "7d"}
REASON_WORDS = {**animation.REASONS, "": ""}


def render_live_monitor() -> None:
    ui.page_header("Live monitor", "How the gateway has been doing, in numbers.")
    ui.require_api()
    _summary()


def render_requests() -> None:
    ui.page_header(
        "Requests",
        "Every request the gateway handled. Only metadata is stored: never the "
        "message, the answer or a key.",
    )
    ui.require_api()
    _requests()


def render_providers() -> None:
    ui.page_header("Providers", "The AI providers behind the gateway, and whether each is reachable now.")
    ui.require_api()
    _providers()


def _summary() -> None:
    window_label = st.segmented_control(
        "Period", list(WINDOWS), default="Last 24 hours", key="monitor_window"
    ) or "Last 24 hours"
    with ui.api_client() as client:
        try:
            report = client.monitoring_summary(window=WINDOWS[window_label])
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    totals = report.totals
    cols = st.columns(4)
    cols[0].metric("Requests", f"{totals.requests:,}")
    cols[1].metric("OK", format_percent(totals.success_rate), help=ui.STATUS_HELP)
    cols[2].metric("OK via backup", format_percent(totals.degraded_rate), help=ui.STATUS_HELP)
    cols[3].metric("Refused / failed", format_percent(totals.error_rate), help=ui.STATUS_HELP)
    cols = st.columns(4)
    cols[0].metric("Typical time (P50)", format_ms(totals.latency.p50_ms),
                   help="Half of the requests were faster than this.")
    cols[1].metric("Slow end (P95)", format_ms(totals.latency.p95_ms),
                   help="95% of requests were faster than this; the slowest 5% took longer.")
    cols[2].metric("Retries", f"{totals.retry_count:,}")
    cols[3].metric("Cost per accepted result", format_usd(totals.cost_per_accepted_result_usd),
                   help="All spend, including retries and rejected answers, divided by the "
                        "results that were actually usable.")
    if report.by_provider:
        st.dataframe(
            [
                {
                    "Answered by": animation.provider_label(row.provider),
                    "Requests": row.requests,
                    "OK": format_percent(row.success_rate),
                    "Via backup": format_percent(row.degraded_rate),
                    "P95": format_ms(row.latency.p95_ms),
                    "Cost": format_usd(row.cost_usd),
                }
                for row in report.by_provider
            ],
            hide_index=True,
            width="stretch",
        )


def _requests() -> None:
    a, b, _ = st.columns([1, 1, 2])
    status_word = a.selectbox("Outcome", ["All", *ui.STATUS_WORDS.values()], key="monitor_status")
    kind_word = b.selectbox("Type", ["All", "Help-desk ticket", "Free text"], key="monitor_kind")
    status = {v: k for k, v in ui.STATUS_WORDS.items()}.get(status_word)
    kind = {"Help-desk ticket": "helpdesk", "Free text": "generation"}.get(kind_word)
    filters = (status, kind)
    if st.session_state.get("monitor_filters") != filters:
        st.session_state["monitor_filters"] = filters
        st.session_state[PAGE_KEY] = 0
    page = st.session_state.get(PAGE_KEY, 0)

    with ui.api_client() as client:
        try:
            result = client.requests(status=status, kind=kind, limit=PAGE_SIZE, offset=page * PAGE_SIZE)
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    if not result.items:
        st.info("No requests yet. Send one from Test lab → Playground.")
        return
    rows = [
        {
            "When (UTC)": format_utc(item.occurred_at),
            "Type": "Ticket" if item.kind == "helpdesk" else "Free text",
            "Outcome": ui.STATUS_WORDS.get(item.status, item.status),
            "Answered by": animation.provider_label(item.provider) if item.provider else "rules only",
            "Route": " → ".join(animation.provider_label(p) for p in item.providers_tried),
            "Retries": item.retry_count,
            "Why backup / refusal": REASON_WORDS.get(
                item.fallback_reason or item.extraction_reason or item.error_code or "",
                (item.fallback_reason or item.extraction_reason or item.error_code or "").replace("_", " "),
            ),
            "Time": format_ms(item.duration_ms),
            "Cost": format_usd(item.cost_usd),
        }
        for item in result.items
    ]
    st.dataframe(rows, hide_index=True, width="stretch")
    pages = max(1, -(-result.total // PAGE_SIZE))
    left, middle, right, download = st.columns([1, 2, 1, 2])
    if left.button("Previous", disabled=page == 0, key="monitor_prev"):
        st.session_state[PAGE_KEY] = page - 1
        st.rerun()
    middle.markdown(f"Page {page + 1} of {pages} ({result.total:,} requests)")
    if right.button("Next", disabled=page + 1 >= pages, key="monitor_next"):
        st.session_state[PAGE_KEY] = page + 1
        st.rerun()
    download.download_button(
        "Download this page (Excel)",
        storage.build_workbook({"Requests": rows}),
        file_name="gateway_requests.xlsx",
        key="monitor_download",
    )


def _providers() -> None:
    with ui.api_client() as client:
        try:
            providers = client.providers()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
        rows = []
        for provider in providers:
            try:
                health = client.provider_health(provider.name)
                state, detail = health.status, health.detail or ""
                circuit = health.circuit.state if health.circuit else ""
            except DashboardApiError as error:
                state, detail, circuit = "unknown", error.message, ""
            rows.append(
                {
                    "Provider": animation.provider_label(provider.name),
                    "Default": "yes" if provider.is_default else "",
                    "Models": ", ".join(provider.models),
                    "Status": state,
                    "Circuit": circuit,
                    "Detail": detail,
                }
            )
    st.dataframe(rows, hide_index=True, width="stretch")
    if any(r["Provider"] == animation.provider_label("openai") and r["Status"] == "unavailable"
           and "auth" in r["Detail"].lower() for r in rows):
        st.warning(
            "Groq is rejecting the API key. Create a new key at console.groq.com and paste it "
            "into the API service's OPENAI_API_KEY setting on Render (no spaces or quotes). "
            "Until then requests that need it are answered by the backup path."
        )
