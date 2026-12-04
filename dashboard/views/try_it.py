"""AI feature: summarise a fault report into fixed fields through the adapter."""

from __future__ import annotations

import streamlit as st

from dashboard import examples, ui
from dashboard.client import DashboardApiError
from dashboard.views.common import load_providers, provider_picker, show_result

RESULT_KEY = "try_result"


def render_try_it() -> None:
    ui.page_header(
        "M4 · AI feature: fault report → fixed fields",
        "One task, run through the adapter: a staff member's IT fault report is turned "
        "into five fixed fields. The AI must return exactly these fields; if it fails or "
        "answers nonsense, the rule-based fallback fills them instead.",
    )
    ui.require_api()
    providers = load_providers()
    saved = examples.load_examples()
    names = [item["name"] for item in saved]

    choice = st.selectbox("Example fault report", names, key="try_example")
    text = next(item["message"] for item in saved if item["name"] == choice)
    message = st.text_area(
        "Fault report (edit freely)",
        value=text,
        height=110,
        key=f"try_message_{choice}",
        max_chars=examples.MAX_MESSAGE,
    )
    provider, model = provider_picker(providers, key="try")
    if st.button("Summarise through the adapter", type="primary", key="try_send"):
        if len(message.strip()) < 10:
            st.warning("Write at least 10 characters.")
        else:
            with st.spinner("Waiting for the adapter…"), ui.api_client() as client:
                try:
                    probe = client.summarize_message(message.strip(), provider=provider, model=model)
                except DashboardApiError as error:
                    ui.render_api_error(error)
                    probe = None
            st.session_state[RESULT_KEY] = ("helpdesk", probe) if probe else None

    result = st.session_state.get(RESULT_KEY)
    if result:
        st.subheader("Route and result")
        show_result(*result)

    _manage_examples(saved)


def _manage_examples(saved: list[dict[str, str]]) -> None:
    with st.expander("Edit the example fault reports"):
        st.caption(
            "Add, change or delete the examples offered above. Each needs a name and at "
            "least 10 characters. Saved on this console; Reset brings back the defaults."
        )
        edited = st.data_editor(
            saved,
            num_rows="dynamic",
            width="stretch",
            key="examples_editor",
            column_config={
                "name": st.column_config.TextColumn("Name", max_chars=examples.MAX_NAME, required=True),
                "message": st.column_config.TextColumn(
                    "Message", max_chars=examples.MAX_MESSAGE, required=True, width="large"
                ),
            },
        )
        left, right = st.columns([1, 1])
        if left.button("Save examples", key="examples_save"):
            examples.save_examples([dict(row) for row in edited if row])
            st.success("Saved.")
            st.rerun()
        if right.button("Reset to defaults", key="examples_reset"):
            examples.reset_examples()
            st.rerun()
