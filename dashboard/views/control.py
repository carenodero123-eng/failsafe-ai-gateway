"""Control: change how the gateway behaves while it runs.

Every change applies to the very next request from every application, with
no change to the applications themselves. Changes are temporary: Reset (or a
restart) returns to the deployed configuration.
"""

from __future__ import annotations

import streamlit as st

from dashboard import animation, ui
from dashboard.client import DashboardApiError

NONE = "None"


def render_settings() -> None:
    ui.page_header(
        "Gateway settings",
        "Change which AI answers and how requests are protected, while the gateway runs. "
        "Applications send exactly the same requests, so providers can be swapped without "
        "touching them. Changes last until Reset or a restart.",
    )
    ui.require_api()
    with ui.api_client() as client:
        try:
            runtime = client.runtime_status()
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    _settings_form(runtime)


def render_models() -> None:
    ui.page_header(
        "Model versions",
        "The approved list of AI models. Requests may only use models on it.",
    )
    ui.require_api()
    _models()


def _settings_form(runtime: dict) -> None:
    effective, configured = runtime["effective"], runtime["configured"]
    providers: list[str] = runtime["providers"]
    label = animation.provider_label

    if runtime.get("overridden"):
        ui.tags([("Changed from deployment: " + ", ".join(runtime["overridden"]), "warn")])

    with st.form("control_settings"):
        a, b, c = st.columns(3)
        default = a.selectbox(
            "Default provider", providers, index=providers.index(effective["default_provider"]),
            format_func=label, help="Answers every request that does not name a provider.",
        )
        backup_options = [NONE, *providers]
        backup = b.selectbox(
            "Backup provider", backup_options,
            index=backup_options.index(effective["secondary_provider"] or NONE),
            format_func=lambda v: v if v == NONE else label(v),
            help="Tried next when the default provider fails.",
        )
        fallback = c.toggle(
            "Offline fallback on", value=bool(effective["fallback_provider"]),
            help="The Simulated AI answers when every other provider has failed.",
        )
        d, e, f, g = st.columns(4)
        timeout = d.number_input("Timeout per attempt (s)", 0.5, 120.0,
                                 float(effective["timeout_seconds"]), step=0.5)
        attempts = e.number_input("Attempts per provider", 1, 10, int(effective["max_attempts"]))
        threshold = f.number_input("Failures before circuit opens", 1, 20,
                                   int(effective["circuit_failure_threshold"]))
        recovery = g.number_input("Circuit recovery time (s)", 1.0, 3600.0,
                                  float(effective["circuit_recovery_seconds"]), step=5.0)
        h, i, j = st.columns(3)
        per_request = h.number_input("Budget per request (USD)", 0.0, 1000.0,
                                     float(effective["budget_per_request_usd"]), step=0.01, format="%.4f")
        daily = i.number_input("Budget per day (USD)", 0.0, 100000.0,
                               float(effective["budget_daily_usd"]), step=1.0)
        rate = j.number_input("Requests per minute per key (0 = no limit)", 0, 100000,
                              int(effective["rate_limit_requests"]))
        applied = st.form_submit_button("Apply changes", type="primary")

    if applied:
        wanted = {
            "default_provider": default,
            "secondary_provider": "" if backup == NONE else backup,
            "fallback_enabled": fallback,
            "timeout_seconds": timeout,
            "max_attempts": int(attempts),
            "circuit_failure_threshold": int(threshold),
            "circuit_recovery_seconds": recovery,
            "budget_per_request_usd": round(per_request, 6),
            "budget_daily_usd": round(daily, 2),
            "rate_limit_requests": int(rate),
        }
        current = dict(effective)
        current["secondary_provider"] = current["secondary_provider"] or ""
        current["fallback_enabled"] = bool(current["fallback_provider"])
        changes = {k: v for k, v in wanted.items() if current.get(k) != v}
        if not changes:
            st.info("Nothing changed.")
        else:
            _apply(lambda client: client.change_runtime(changes), "Applied: " + ", ".join(changes))

    left, right = st.columns([1, 3])
    if left.button("Reset to deployment", key="control_reset"):
        _apply(lambda client: client.reset_runtime(), "Back to the deployed configuration.")
    right.caption(
        f"Deployed configuration: default {label(configured['default_provider'])}, "
        f"timeout {configured['timeout_seconds']:g} s, {configured['max_attempts']} attempts, "
        f"{configured['rate_limit_requests']} requests/min."
    )


def _apply(action, message: str) -> None:
    with ui.api_client() as client:
        try:
            action(client)
        except DashboardApiError as error:
            st.error(error.message)
            return
    st.toast(message)
    st.rerun()


def _models() -> None:
    st.caption(
        "Retire a model and "
        "requests for it are refused at once; approve a new version and it can be used. "
        "A permanent change is made in the reviewed manifest file, which reruns the "
        "regression tests in CI; changes here are temporary."
    )
    with ui.api_client() as client:
        try:
            listing = client.model_versions().models
        except DashboardApiError as error:
            ui.render_api_error(error)
            return
    st.dataframe(
        [
            {
                "Provider": animation.provider_label(m.provider),
                "Model": m.model,
                "Version": m.version,
                "Status": m.status,
                "Offered by provider": "yes" if m.configured else "no",
            }
            for m in listing
        ],
        hide_index=True,
        width="stretch",
    )
    keys = [f"{m.provider}/{m.model}" for m in listing]
    by_key = {f"{m.provider}/{m.model}": m for m in listing}

    change_tab, add_tab, remove_tab = st.tabs(["Change a model", "Approve a model", "Remove a model"])
    with change_tab, st.form("model_change"):
        chosen = st.selectbox("Model", keys, key="model_change_pick")
        current = by_key[chosen] if chosen else None
        a, b = st.columns(2)
        statuses = ["active", "deprecated", "retired"]
        status = a.selectbox("Status", statuses,
                             index=statuses.index(current.status) if current else 0)
        version = b.text_input("Version", value=current.version if current else "")
        if st.form_submit_button("Save") and current:
            changes = {}
            if status != current.status:
                changes["status"] = status
            if version.strip() and version.strip() != current.version:
                changes["version"] = version.strip()
            if changes:
                _apply(
                    lambda client: client.change_model(current.provider, current.model, changes),
                    f"{chosen}: " + ", ".join(f"{k} = {v}" for k, v in changes.items()),
                )
            else:
                st.info("Nothing changed.")
    with add_tab, st.form("model_add"):
        providers = sorted({m.provider for m in listing})
        a, b, c = st.columns(3)
        provider = a.selectbox("Provider", providers, format_func=animation.provider_label)
        model = b.text_input("Model name")
        version = c.text_input("Version", value="1.0.0")
        if st.form_submit_button("Approve") and model.strip():
            entry = {"provider": provider, "model": model.strip(), "version": version.strip() or "1.0.0"}
            _apply(lambda client: client.add_model(entry), f"Approved {provider}/{model.strip()}")
    with remove_tab, st.form("model_remove"):
        chosen_remove = st.selectbox("Model", keys, key="model_remove_pick")
        if st.form_submit_button("Remove") and chosen_remove:
            target = by_key[chosen_remove]
            _apply(
                lambda client: client.remove_model(target.provider, target.model),
                f"Removed {chosen_remove}",
            )
    if st.button("Restore the reviewed list", key="models_reset"):
        _apply(lambda client: client.reset_models(), "Approved list restored.")
