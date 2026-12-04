"""IT Fault Desk: an example application built on the FailSafe AI Gateway.

Run with ``streamlit run faultdesk/app.py --server.port 8502`` or
``.\\scripts\\faultdesk.ps1``. Office staff report faults in plain words; the
application asks the gateway to turn each report into a structured ticket and
keeps the tickets in its own database.

The application owns the users, the business task and the tickets. The gateway
owns reliability (timeouts, retries, budget, fallback, logging). The AI
provider owns the intelligence. That split is the point of this example.
"""

from __future__ import annotations

import html
import json
import os

import streamlit as st

from faultdesk import __version__
from faultdesk.gateway import GatewayClient, GatewayError
from faultdesk.store import NOT_STRUCTURED, SEVERITIES, TicketStore

GATEWAY_URL = os.environ.get("FAULTDESK_GATEWAY_URL", "http://127.0.0.1:8000").strip()
GATEWAY_KEY = os.environ.get("FAULTDESK_API_KEY", "").strip() or None
PREFERRED_PROVIDER = os.environ.get("FAULTDESK_PROVIDER", "").strip() or None

PROVIDER_CHOICES = {
    "Gateway default": None,
    "Live AI (openai / Groq)": "openai",
    "Offline fake provider": "fake",
}

EXAMPLES = {
    "Write my own": ("", "", ""),
    "Server rack overheating": (
        "Amina (IT support)",
        "Main server room",
        "Server rack 2 shut down twice overnight. It was hot to touch, about 78 C, and the "
        "cooling fan was grinding. We were down for 45 minutes. I replaced the cooling fan "
        "and restarted the rack. Severity: high.",
    ),
    "Air conditioning stopped": (
        "Brian (facilities)",
        "Floor 2 open office",
        "Machine: Air-conditioning unit AC-4\nFault: Compressor stopped and the office "
        "overheated\nTemperature: 31 C\nDowntime: 3 hours\nAction taken: Reset the compressor "
        "and cleaned the filter\nSeverity: medium",
    ),
    "Printer jamming (vague report)": (
        "",
        "Floor 3",
        "The office printer on floor 3 kept jamming this afternoon. Not sure how long it was "
        "out of use. Someone looked at it.",
    ),
}

SEVERITY_STYLE = {
    "critical": ("🟥", "#B91C1C"),
    "high": ("🔴", "#E11D48"),
    "medium": ("🟠", "#D97706"),
    "low": ("🟢", "#16A34A"),
    None: ("⚪", "#64748B"),
}

CSS = """
<style>
.block-container { padding-top: 1.6rem; max-width: 1300px; }
.fd-hero { background: linear-gradient(120deg, #EA580C 0%, #DB2777 50%, #0D9488 100%);
        color: #fff; border-radius: 18px; padding: 22px 28px; margin-bottom: 18px;
        box-shadow: 0 10px 26px rgba(234, 88, 12, .18); }
.fd-hero h1 { color: #fff; margin: 0 0 6px; padding: 0; font-size: 2.1rem; }
.fd-hero p { color: rgba(255,255,255,.93); margin: 0; font-size: 1.02rem; }
.fd-badge { display: inline-block; padding: 3px 12px; border-radius: 999px; color: #fff;
        font-weight: 700; font-size: .8rem; margin: 0 6px 6px 0; }
.fd-card { background: #fff; border-radius: 14px; padding: 16px 18px; border: 1px solid #E5E7EB;
        box-shadow: 0 4px 14px rgba(31,41,55,.06); }
.fd-card h4 { margin: 0 0 8px; padding: 0; }
.fd-field { display: flex; gap: 10px; padding: 6px 0; border-bottom: 1px dashed #E5E7EB; }
.fd-field b { min-width: 130px; color: #475569; }
.fd-layer { border-radius: 12px; padding: 12px 16px; color: #fff; margin: 6px 0; }
.fd-layer b { font-size: 1.05rem; }
.fd-arrow { text-align: center; color: #94A3B8; font-weight: 800; }
div[data-testid="stMetric"] { background: #fff; border-radius: 14px; padding: 12px 16px;
        border-left: 6px solid #EA580C; box-shadow: 0 4px 12px rgba(31,41,55,.06); }
</style>
"""


def _badge(text: str, color: str) -> str:
    return f'<span class="fd-badge" style="background:{color}">{html.escape(text)}</span>'


def _structured_by(ticket: dict[str, object]) -> str:
    extraction = ticket.get("extraction")
    if extraction == "provider":
        return f"AI ({ticket.get('provider')})"
    if extraction == "deterministic":
        return "Rule-based fallback"
    if extraction == NOT_STRUCTURED:
        return "Not structured yet"
    return str(extraction)


def _ticket_card(ticket: dict[str, object]) -> None:
    icon, color = SEVERITY_STYLE.get(ticket.get("severity"), SEVERITY_STYLE[None])
    extraction = ticket.get("extraction")
    badges = [
        _badge(f"Ticket #{ticket['id']}", "#334155"),
        _badge(f"severity: {ticket.get('severity') or 'unknown'}", color),
        _badge(str(ticket.get("status")), "#0D9488" if ticket.get("status") == "open" else "#64748B"),
    ]
    if extraction == "provider":
        badges.append(_badge("structured by the AI model", "#7C3AED"))
    elif extraction == "deterministic":
        badges.append(_badge("structured by the rule-based fallback", "#D97706"))
    else:
        badges.append(_badge("waiting for the gateway", "#64748B"))
    temperature = ticket.get("temperature")
    unit = ticket.get("temperature_unit") or ""
    fields = [
        ("Machine", ticket.get("machine")),
        ("Fault", ticket.get("fault_description")),
        ("Temperature", f"{temperature:g} {unit}".strip() if temperature is not None else None),
        ("Downtime", ticket.get("downtime")),
        ("Action taken", ticket.get("action_taken")),
        ("Location", ticket.get("location")),
        ("Reported by", ticket.get("reporter")),
    ]
    rows = "".join(
        f'<div class="fd-field"><b>{html.escape(label)}</b>'
        f"<span>{html.escape(str(value)) if value not in (None, '') else '<i>not stated</i>'}"
        "</span></div>"
        for label, value in fields
    )
    heading = ticket.get("machine") or (
        f"Equipment in {ticket['location']}" if ticket.get("location") else "Unidentified equipment"
    )
    st.markdown(
        f'<div class="fd-card" style="border-top:5px solid {color}">'
        f"<h4>{icon} {html.escape(str(heading))}</h4>"
        f"{''.join(badges)}{rows}</div>",
        unsafe_allow_html=True,
    )
    missing = json.loads(ticket.get("missing_fields") or "[]") if ticket.get("missing_fields") else []
    if extraction == "deterministic":
        st.caption(
            "The AI was unavailable or its answer was unusable "
            f"({ticket.get('extraction_reason')}), so the gateway's rule-based fallback "
            "filled only what the report states for certain. The ticket was still created."
        )
    if missing:
        st.caption("Not stated in the report: " + ", ".join(name.replace("_", " ") for name in missing))
    if ticket.get("gateway_request"):
        st.caption(
            f"Gateway request {ticket.get('gateway_request')} · providers tried: "
            f"{ticket.get('providers_tried') or '—'} · {ticket.get('latency_ms')} ms"
        )


def _structure(client: GatewayClient, description: str, provider: str | None):
    try:
        return client.structure(description, provider=provider), None
    except GatewayError as error:
        return None, error


def render_report(store: TicketStore, provider: str | None) -> None:
    st.subheader("Report a fault")
    st.write(
        "Describe what went wrong in your own words. You don't need any special "
        "format: the AI gateway turns it into a structured ticket for IT support."
    )
    example = st.selectbox("Start from an example (optional)", list(EXAMPLES), key="fd_example")
    reporter, location, text = EXAMPLES[example]
    with st.form("fd_report_form", clear_on_submit=False):
        columns = st.columns(2)
        reporter = columns[0].text_input("Your name (optional)", value=reporter, key=f"fd_reporter_{example}")
        location = columns[1].text_input("Where is it?", value=location, key=f"fd_location_{example}")
        description = st.text_area(
            "What happened?",
            value=text,
            height=150,
            max_chars=8000,
            key=f"fd_description_{example}",
            placeholder="e.g. The meeting-room projector switched off and smells of burning…",
        )
        submitted = st.form_submit_button("Create ticket", type="primary")
    if not submitted:
        return
    if len(description.strip()) < 10:
        st.warning("Please describe the fault in at least 10 characters.")
        return
    with st.spinner("Sending your report through the AI gateway…"), GatewayClient(
        GATEWAY_URL, api_key=GATEWAY_KEY
    ) as client:
        result, error = _structure(client, description, provider)
    if error is not None and not error.unreachable:
        st.error(f"The gateway refused the report: {error.message} ({error.code})")
        return
    ticket_id = store.add(description, result, reporter=reporter, location=location)
    ticket = store.get(ticket_id)
    if result is None:
        st.warning(
            "The AI gateway could not be reached, so your report was saved as it is. "
            "IT support can structure it later from the Tickets tab."
        )
    elif result.used_ai:
        st.success(f"Ticket #{ticket_id} created and structured by the AI model.")
    else:
        st.success(
            f"Ticket #{ticket_id} created. The AI was not available, so the gateway's "
            "fallback structured it."
        )
    if ticket:
        _ticket_card(ticket)


def render_tickets(store: TicketStore, provider: str | None) -> None:
    tickets = store.list()
    open_tickets = [ticket for ticket in tickets if ticket["status"] == "open"]
    row = st.columns(4)
    row[0].metric("Open tickets", len(open_tickets))
    row[1].metric(
        "Urgent (high/critical)",
        sum(1 for ticket in open_tickets if ticket.get("severity") in {"high", "critical"}),
    )
    row[2].metric("Structured by AI", sum(1 for ticket in tickets if ticket["extraction"] == "provider"))
    row[3].metric(
        "Structured by fallback",
        sum(1 for ticket in tickets if ticket["extraction"] == "deterministic"),
    )
    if not tickets:
        st.info("No tickets yet. Report a fault in the first tab.")
        return

    columns = st.columns(2)
    status_filter = columns[0].selectbox("Status", ["All", "open", "closed"], key="fd_status")
    severity_filter = columns[1].selectbox("Severity", ["All", *SEVERITIES], key="fd_severity")
    shown = store.list(
        status=None if status_filter == "All" else status_filter,
        severity=None if severity_filter == "All" else severity_filter,
    )
    st.dataframe(
        [
            {
                "#": ticket["id"],
                "Reported (UTC)": str(ticket["created_at"]).replace("T", " ")[:16],
                "Severity": f"{SEVERITY_STYLE.get(ticket.get('severity'), SEVERITY_STYLE[None])[0]} "
                f"{ticket.get('severity') or 'unknown'}",
                "Status": ticket["status"],
                "Machine": ticket.get("machine") or "—",
                "Fault": ticket.get("fault_description") or "—",
                "Location": ticket.get("location") or "—",
                "Structured by": _structured_by(ticket),
            }
            for ticket in shown
        ],
        hide_index=True,
        width="stretch",
    )

    st.markdown("#### Work on a ticket")
    labels = {
        ticket["id"]: f"#{ticket['id']} · {ticket.get('machine') or 'Unidentified'} · "
        f"{ticket.get('severity') or 'unknown'} · {ticket['status']}"
        for ticket in tickets
    }
    selected = st.selectbox(
        "Ticket", list(labels), format_func=lambda key: labels[key], key="fd_selected"
    )
    ticket = store.get(int(selected))
    if ticket is None:
        return
    left, right = st.columns([3, 2])
    with left:
        _ticket_card(ticket)
    with right:
        st.markdown("**Original report**")
        st.code(str(ticket["description"]), language=None, wrap_lines=True)
        actions = st.columns(2)
        if ticket["status"] == "open":
            if actions[0].button("Close ticket", key="fd_close", width="stretch"):
                store.set_status(ticket["id"], "closed")
                st.rerun()
        elif actions[0].button("Re-open ticket", key="fd_reopen", width="stretch"):
            store.set_status(ticket["id"], "open")
            st.rerun()
        if actions[1].button(
            "Structure again", key="fd_restructure", width="stretch", type="primary"
        ):
            with GatewayClient(GATEWAY_URL, api_key=GATEWAY_KEY) as client:
                result, error = _structure(client, str(ticket["description"]), provider)
            if result is not None:
                store.restructure(ticket["id"], result)
                st.rerun()
            st.error(f"Still not possible: {error.message if error else 'unknown error'}")


def render_how(provider: str | None) -> None:
    st.subheader("How this application uses the gateway")
    st.write(
        "This Fault Desk is an **application**: it has users (office staff and IT "
        "support), a business task (fault tickets) and its own data. It does not "
        "contain any AI logic or reliability code. For that it calls the "
        "**FailSafe AI Gateway**, which sits between it and the AI providers."
    )
    layers = [
        ("IT Fault Desk (this application)", "#EA580C",
         "Owns the users, the reporting form, the ticket list and the ticket database "
         "(including the reporter's own words)."),
        ("FailSafe AI Gateway (the middleware)", "#7C3AED",
         "Owns reliability: one API, timeouts, retries, budget limit, fallback, output "
         "checking and a request log with no report text or secrets."),
        ("AI provider", "#0D9488",
         "Owns the intelligence: a real model (Groq) or the offline fake provider. "
         "The Fault Desk never talks to it directly."),
    ]
    for index, (title, color, body) in enumerate(layers):
        if index:
            st.markdown('<div class="fd-arrow">▼ calls ▼</div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="fd-layer" style="background:{color}"><b>{html.escape(title)}</b>'
            f"<br>{html.escape(body)}</div>",
            unsafe_allow_html=True,
        )
    st.markdown("#### What the Fault Desk gets for free from the gateway")
    st.markdown(
        "- **Provider independence:** switching AI company is one setting (try the "
        "sidebar), not a code change.\n"
        "- **Never stuck:** every AI call has a deadline, and temporary failures are retried.\n"
        "- **Still works when the AI is down:** the rule-based fallback creates the ticket, "
        "and the app says so honestly.\n"
        "- **Cost control:** the gateway's budget limit protects the department.\n"
        "- **Evidence:** every request is logged and measured in the gateway's dashboard.\n"
        "- **If even the gateway is down,** the report is saved and can be structured later."
    )
    st.caption(
        f"Gateway address: {GATEWAY_URL} · AI provider choice: "
        f"{provider or 'gateway default'} · IT Fault Desk v{__version__}"
    )


def main() -> None:
    st.set_page_config(page_title="IT Fault Desk", page_icon=":material/build:", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    store = TicketStore()

    with st.sidebar:
        st.markdown("### :material/build: IT Fault Desk")
        st.caption("Example application built on the FailSafe AI Gateway")
        with GatewayClient(GATEWAY_URL, api_key=GATEWAY_KEY) as client:
            ready = client.is_ready()
        st.markdown(
            _badge("AI gateway: connected", "#16A34A")
            if ready
            else _badge("AI gateway: unreachable", "#E11D48"),
            unsafe_allow_html=True,
        )
        if not ready:
            st.caption("Tickets are still saved and can be structured later.")
        names = list(PROVIDER_CHOICES)
        preferred = next(
            (
                index
                for index, name in enumerate(names)
                if PROVIDER_CHOICES[name] == PREFERRED_PROVIDER
            ),
            0,
        )
        choice = st.radio(
            "AI provider (chosen in the gateway)",
            names,
            index=preferred,
            key="fd_provider",
            help="The Fault Desk only tells the gateway which provider it would like. "
            "Changing this needs no code change: that is provider independence.",
        )
        provider = PROVIDER_CHOICES[choice]

    st.markdown(
        '<div class="fd-hero"><h1>IT Fault Desk</h1><p>Report equipment faults in plain '
        "words. The FailSafe AI Gateway turns each report into a structured ticket, even "
        "when the AI service is down.</p></div>",
        unsafe_allow_html=True,
    )
    report_tab, tickets_tab, how_tab = st.tabs(
        ["📝 Report a fault", "🎫 Tickets", "🧩 How this app uses the gateway"]
    )
    with report_tab:
        render_report(store, provider)
    with tickets_tab:
        render_tickets(store, provider)
    with how_tab:
        render_how(provider)


main()
