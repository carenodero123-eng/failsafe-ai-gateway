"""Pieces shared by the console pages: provider choices and request results."""

from __future__ import annotations

import streamlit as st

from dashboard import animation, ui
from dashboard.client import DashboardApiError
from dashboard.formatting import format_ms, format_usd
from dashboard.models import ProviderSummary
from dashboard.testing import Probe

DEFAULT_CHOICE = "Gateway's choice (default provider)"


def load_providers() -> list[ProviderSummary]:
    with ui.api_client() as client:
        try:
            return client.providers()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return []


def provider_picker(
    providers: list[ProviderSummary], *, key: str, include_faults: bool = False
) -> tuple[str | None, str | None]:
    """Provider and model selectors; ``None`` means 'let the gateway choose'."""

    usable = [p for p in providers if include_faults or p.name != "faults"]
    labels = {DEFAULT_CHOICE: None} | {
        f"{animation.provider_label(p.name)} ({p.name})": p for p in usable
    }
    left, right = st.columns(2)
    choice = left.selectbox("Provider", list(labels), key=f"{key}_provider")
    provider = labels[choice]
    if provider is None:
        right.selectbox("Model", ["provider's default model"], key=f"{key}_model_none", disabled=True)
        return None, None
    model = right.selectbox(
        "Model",
        provider.models,
        index=provider.models.index(provider.default_model),
        key=f"{key}_model_{provider.name}",
    )
    return provider.name, model


def show_result(kind: str, probe: Probe, *, animate: bool = True) -> None:
    """The route animation, then the ticket or answer, then one line of facts."""

    body = probe.payload if isinstance(probe.payload, dict) else {}
    stages = animation.route_stages(kind, probe.status_code, body)
    if animate:
        rows = 1 + len(stages) // 6
        st.iframe(animation.route_html(stages), height=100 * rows + 10)

    if probe.status_code != 200:
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        st.error(
            f"HTTP {probe.status_code}: {error.get('message') or 'the gateway returned an error.'}"
        )
        return

    if kind == "helpdesk":
        summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
        ui.ticket(summary)
        how = (
            "fields written by the AI provider"
            if body.get("extraction") == "provider"
            else "fields filled by the rule-based fallback"
        )
    else:
        st.markdown(f"> {str(body.get('content', ''))[:1500]}")
        how = ""
    usage = body.get("total_tokens") or (body.get("usage") or {}).get("total_tokens")
    ui.facts(
        [
            f"Answered by {animation.provider_label(body.get('provider'))}"
            + (f" ({body.get('model')})" if body.get("model") else ""),
            how,
            f"{format_ms(probe.elapsed_ms)} round trip",
            f"{usage} tokens" if usage else "",
            format_usd(float(body.get("cost_usd") or 0)),
        ]
    )
