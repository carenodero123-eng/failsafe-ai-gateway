"""Stored data: where the project keeps its records, with Excel export."""

from __future__ import annotations

from datetime import datetime

import streamlit as st

from dashboard import storage, testing, ui
from dashboard.client import DashboardApiError

DATABASE_FILE = testing.PROJECT_ROOT / "data" / "ai_adapter.db"
REQUEST_EXPORT_LIMIT = 2000

REQUEST_COLUMNS = [
    ("request_id", "Unique ID of the request (also returned to the caller)"),
    ("occurred_at", "When it finished (UTC)"),
    ("kind", "generation or helpdesk"),
    ("selected_provider / provider", "Provider asked for, and provider that answered"),
    ("providers_tried", "Every provider the gateway tried, in order"),
    ("model", "Model that produced the answer"),
    ("duration_ms", "End-to-end time"),
    ("prompt/completion/total_tokens", "Token usage"),
    ("cost_usd", "Estimated cost from configured prices"),
    ("retry_count", "How many retries were needed"),
    ("fallback_used / fallback_reason", "Whether the fallback answered, and why"),
    ("status", "success, degraded (rule-based) or error"),
    ("error_code / http_status", "Normalised error and HTTP status"),
    ("extraction / missing_field_count", "Help-desk messages: AI or rule-based, fields left empty"),
]

NOT_STORED = (
    "Prompts, AI answers, help-desk message text, API keys and request headers are "
    "never stored. The log is safe to share with operations staff."
)

SHEET_NOTES = [
    ("Requests", "One row per request from the request-log database (newest first)."),
    ("Test runs", "Summary of every test-suite and scenario run started from the dashboard."),
    ("Feature tests", "Live checks and automated tests of the six core features."),
    ("Load tests", "One row per load-test burst: requests, successes, 429s, latency, cost."),
    ("Live API checks", "Every black-box check of the running service."),
]


def _requests() -> tuple[list[dict[str, object]], int | None, str | None]:
    if not ui.status().reachable:
        return [], None, "The API is not running, so the request log cannot be read."
    rows: list[dict[str, object]] = []
    total: int | None = None
    with ui.api_client() as client:
        try:
            offset = 0
            while offset < REQUEST_EXPORT_LIMIT:
                page = client.requests(limit=200, offset=offset)
                total = page.total
                rows.extend(item.model_dump(mode="json") for item in page.items)
                if len(page.items) < 200:
                    break
                offset += 200
        except DashboardApiError as error:
            return rows, total, error.message
    for row in rows:
        row["providers_tried"] = ", ".join(row.get("providers_tried") or [])
    return rows, total, None


def _size(path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return "not created yet"
    return f"{size / 1024:,.0f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:,.1f} MB"


def render_data() -> None:
    ui.hero(
        "Data",
        "Stored data",
        "Everything the project records: the request log in its database, and "
        "every test you run from this dashboard. View it here, or download it "
        "all as one Excel workbook.",
    )

    requests, total, problem = _requests()
    tables = {
        "Requests": requests,
        "Test runs": testing.load_records("test_runs"),
        "Feature tests": testing.load_records("feature_tests"),
        "Load tests": testing.load_records("load_tests"),
        "Live API checks": testing.load_records("live_checks"),
    }

    row = st.columns(5)
    row[0].metric("Requests stored", "—" if total is None else f"{total:,}", border=True)
    row[1].metric("Test runs", f"{len(tables['Test runs']):,}", border=True)
    row[2].metric("Feature tests", f"{len(tables['Feature tests']):,}", border=True)
    row[3].metric("Load tests", f"{len(tables['Load tests']):,}", border=True)
    row[4].metric("Live API checks", f"{len(tables['Live API checks']):,}", border=True)

    st.subheader("Where the data lives")
    columns = st.columns(3)
    with columns[0]:
        ui.card(
            "Request-log database",
            "Every generation and help-desk request, including refused ones, "
            "is written by the API as one row in the request_logs table.",
            accent="violet",
            labels=[
                ("Location", "data/ai_adapter.db (SQLite; PostgreSQL in Docker)"),
                ("Size", _size(DATABASE_FILE)),
                ("Privacy", NOT_STORED),
            ],
        )
    with columns[1]:
        ui.card(
            "Dashboard test results",
            "Results of the tests you run here are kept so they survive a restart "
            "and can be shown to others.",
            accent="teal",
            labels=[
                ("Location", "data/dashboard_*.json (newest 1,000 rows each)"),
                ("Contents", "Test runs, feature tests, load tests, live API checks"),
            ],
        )
    with columns[2]:
        ui.card(
            "Excel workbook",
            "All of the above in one spreadsheet, one sheet per table, ready to "
            "open in Excel and attach to a report.",
            accent="orange",
            labels=[
                ("Saved copy", "data/ai_adapter_results.xlsx"),
                ("Last saved", _size(storage.excel_file())),
            ],
        )

    st.subheader("Excel export")
    workbook = storage.build_workbook(tables, notes=SHEET_NOTES)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    actions = st.columns([1, 1, 2])
    actions[0].download_button(
        "Download Excel workbook",
        data=workbook,
        file_name=f"ai_adapter_results_{stamp}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        width="stretch",
        icon=":material/download:",
        key="excel_download",
    )
    if actions[1].button(
        "Save to data folder", width="stretch", icon=":material/save:", key="excel_save"
    ):
        try:
            path = storage.save_workbook(workbook)
        except OSError as error:
            st.error(f"Could not save the workbook: {type(error).__name__}")
        else:
            st.success(f"Saved to {path}")
    actions[2].caption(
        f"{len(tables)} data sheets plus an About sheet. The request sheet holds up "
        f"to the newest {REQUEST_EXPORT_LIMIT:,} rows."
    )
    if problem:
        st.warning(problem)

    st.subheader("Browse the data")
    tabs = st.tabs([f"{name} ({len(rows):,})" for name, rows in tables.items()])
    for tab, (name, rows) in zip(tabs, tables.items(), strict=True):
        with tab:
            if rows:
                st.dataframe(rows, hide_index=True, width="stretch", height=380)
            else:
                st.info(
                    "Nothing recorded yet. Run something from the Test lab and it "
                    "will appear here."
                )
            if name == "Requests":
                with st.expander("What each request-log column means"):
                    st.dataframe(
                        [{"Column": column, "Meaning": meaning} for column, meaning in REQUEST_COLUMNS],
                        hide_index=True,
                        width="stretch",
                    )
                    st.caption(NOT_STORED)
