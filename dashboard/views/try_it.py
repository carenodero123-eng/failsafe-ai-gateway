"""Try it: send a real request through the gateway and watch its route."""

from __future__ import annotations

import streamlit as st

from dashboard import examples, ui
from dashboard.client import DashboardApiError
from dashboard.views.common import load_providers, provider_picker, show_result

RESULT_KEY = "try_result"


def render_try_it() -> None:
    ui.page_header(
        "Try it",
        "Do what the IT Help Desk application does: send a staff member's message to "
        "the gateway and get back a ticket with five fixed fields. Pick who should answer, "
        "or let the gateway decide.",
    )
    ui.require_api()
    providers = load_providers()
    saved = examples.load_examples()
    names = [item["name"] for item in saved]

    mode = st.segmented_control(
        "Request type",
        ["Help-desk ticket", "Free-text answer"],
        default="Help-desk ticket",
        key="try_mode",
    ) or "Help-desk ticket"

    if mode == "Help-desk ticket":
        choice = st.selectbox("Example message", names, key="try_example")
        text = next(item["message"] for item in saved if item["name"] == choice)
        message = st.text_area(
            "Message from a staff member (edit freely)",
            value=text,
            height=110,
            key=f"try_message_{choice}",
            max_chars=examples.MAX_MESSAGE,
        )
    else:
        message = st.text_area(
            "Prompt",
            value="In one sentence, what does an AI gateway do?",
            height=90,
            key="try_prompt",
            max_chars=4000,
        )

    provider, model = provider_picker(providers, key="try")
    if st.button("Send through the gateway", type="primary", key="try_send"):
        if len(message.strip()) < 10:
            st.warning("Write at least 10 characters.")
        else:
            kind = "helpdesk" if mode == "Help-desk ticket" else "generate"
            with st.spinner("Waiting for the gateway…"), ui.api_client() as client:
                try:
                    probe = (
                        client.summarize_message(message.strip(), provider=provider, model=model)
                        if kind == "helpdesk"
                        else client.generate(message.strip(), provider=provider, model=model, max_tokens=300)
                    )
                except DashboardApiError as error:
                    ui.render_api_error(error)
                    probe = None
            st.session_state[RESULT_KEY] = (kind, probe) if probe else None

    result = st.session_state.get(RESULT_KEY)
    if result:
        st.subheader("Route and result")
        show_result(*result)

    _manage_examples(saved)


def _manage_examples(saved: list[dict[str, str]]) -> None:
    with st.expander("Edit the example messages"):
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
