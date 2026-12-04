"""IT Help Desk: an example application built on the FailSafe AI Gateway.

Run with ``.\\scripts\\servicedesk.ps1`` (port 8502). Office staff describe an
IT problem in plain words; the application asks the gateway to turn each
message into a structured ticket and keeps the tickets in its own database.
Support staff can then edit, close or delete tickets.

The application owns the users, the business task and the tickets. The gateway
owns reliability (timeouts, retries, budget, fallback, logging). The AI
provider owns the intelligence. That split is the point of this example.
"""

from __future__ import annotations

import hmac
import html
import json
import os

import streamlit as st

from servicedesk import __version__
from servicedesk.gateway import GatewayClient, GatewayError, with_default_scheme
from servicedesk.store import CATEGORIES, NOT_SUMMARISED, PRIORITIES, STATUSES, TicketStore

GATEWAY_URL = with_default_scheme(
    os.environ.get("SERVICEDESK_GATEWAY_URL", "http://127.0.0.1:8000")
)
GATEWAY_KEY = os.environ.get("SERVICEDESK_API_KEY", "").strip() or None
PREFERRED_PROVIDER = os.environ.get("SERVICEDESK_PROVIDER", "").strip() or None
APP_PASSWORD = os.environ.get("SERVICEDESK_PASSWORD", "").strip()
# Hosted copies set this so a forgotten password fails closed, not open.
REQUIRE_PASSWORD = os.environ.get("SERVICEDESK_REQUIRE_PASSWORD", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

PROVIDER_CHOICES = {
    "Let the gateway decide": None,
    "Groq (live AI)": "openai",
    "Simulated AI (offline)": "fake",
}

EXAMPLES = {
    "Write my own": ("", "", ""),
    "Locked out before a deadline": (
        "Amina (Finance)",
        "Floor 2",
        "Hi IT, I'm locked out of my account after the password reset and can't log in. "
        "I have a payroll deadline today, please help asap.",
    ),
    "Office Wi-Fi is down": (
        "Brian (Reception)",
        "Whole office",
        "The whole office lost Wi-Fi about ten minutes ago and nobody can reach the "
        "internet or the shared drive.",
    ),
    "Outlook keeps freezing": (
        "Chen (Sales)",
        "Floor 1",
        "Outlook keeps freezing for a few seconds whenever I open an attachment. It's slow "
        "but I can still work.",
    ),
    "Printer toner (no rush)": (
        "",
        "Floor 3",
        "Could someone replace the toner in the floor 3 printer when you get a chance? No rush.",
    ),
    "VPN keeps dropping": (
        "Dana (Accounts)",
        "Working from home",
        "My VPN disconnects every few minutes when I work from home, so I lose my "
        "connection to the finance system.",
    ),
    "Vague message": (
        "",
        "",
        "Hello, just checking in about the thing from last week. Thanks.",
    ),
}

PRIORITY_STYLE = {
    "critical": ("", "#B91C1C"),
    "high": ("", "#C2410C"),
    "medium": ("", "#B45309"),
    "low": ("", "#15803D"),
    None: ("", "#6B7280"),
}

CSS = """
<style>
.block-container { padding-top: 1.6rem; max-width: 1300px; }
.fd-hero { border-left: 6px solid #EA580C; padding: 4px 0 4px 18px; margin-bottom: 18px; }
.fd-hero h1 { color: #1F2937; margin: 0 0 4px; padding: 0; font-size: 2rem; }
.fd-hero p { color: #6B7280; margin: 0; font-size: 1.02rem; max-width: 900px; }
.fd-how { background: #FFF7ED; border: 1px solid #FED7AA; border-radius: 10px;
        padding: 10px 14px; margin-top: 10px; font-size: .92rem; color: #374151; }
.fd-how ol { margin: 4px 0 0 18px; padding: 0; }
.fd-badge { display: inline-block; padding: 3px 12px; border-radius: 999px; color: #fff;
        font-weight: 700; font-size: .8rem; margin: 0 6px 6px 0; }
.fd-card { background: #fff; border-radius: 12px; padding: 16px 18px; border: 1px solid #E5E7EB; }
.fd-card h4 { margin: 0 0 8px; padding: 0; }
.fd-field { display: flex; gap: 10px; padding: 6px 0; border-bottom: 1px dashed #E5E7EB; }
.fd-field b { min-width: 140px; color: #475569; }
.fd-layer { border-radius: 12px; padding: 12px 16px; color: #fff; margin: 6px 0; }
.fd-layer b { font-size: 1.05rem; }
.fd-arrow { text-align: center; color: #94A3B8; font-weight: 800; }
div[data-testid="stMetric"] { background: #fff; border-radius: 10px; padding: 12px 16px;
        border: 1px solid #E5E7EB; }
</style>
"""


def _badge(text: str, color: str) -> str:
    return f'<span class="fd-badge" style="background:{color}">{html.escape(text)}</span>'


def _label(value: object) -> str:
    return str(value).replace("_", " ") if value else "—"


def _summarised_by(ticket: dict[str, object]) -> str:
    extraction = ticket.get("extraction")
    if extraction == "provider":
        return f"AI ({ticket.get('provider')})"
    if extraction == "deterministic":
        return "Rule-based fallback"
    if extraction == NOT_SUMMARISED:
        return "Waiting for the gateway"
    return str(extraction)


def _ticket_card(ticket: dict[str, object]) -> None:
    icon, color = PRIORITY_STYLE.get(ticket.get("priority"), PRIORITY_STYLE[None])
    extraction = ticket.get("extraction")
    badges = [
        _badge(f"Ticket #{ticket['id']}", "#334155"),
        _badge(f"priority: {ticket.get('priority') or 'unknown'}", color),
        _badge(_label(ticket.get("category")), "#2563EB"),
        _badge(str(ticket.get("status")), "#0D9488" if ticket.get("status") == "open" else "#64748B"),
    ]
    if extraction == "provider":
        badges.append(_badge("summarised by the AI model", "#7C3AED"))
    elif extraction == "deterministic":
        badges.append(_badge("summarised by the rule-based fallback", "#D97706"))
    else:
        badges.append(_badge("waiting for the gateway", "#64748B"))
    fields = [
        ("Affected system", ticket.get("affected_system")),
        ("Summary", ticket.get("summary")),
        ("Suggested action", ticket.get("suggested_action")),
        ("Requested by", ticket.get("requester")),
        ("Location", ticket.get("location")),
        ("Support notes", ticket.get("notes")),
    ]
    rows = "".join(
        f'<div class="fd-field"><b>{html.escape(label)}</b>'
        f"<span>{html.escape(str(value)) if value not in (None, '') else '<i>not stated</i>'}"
        "</span></div>"
        for label, value in fields
    )
    title = ticket.get("summary") or "New help-desk ticket"
    st.markdown(
        f'<div class="fd-card" style="border-top:5px solid {color}">'
        f"<h4>{html.escape(str(title))}</h4>{''.join(badges)}{rows}</div>",
        unsafe_allow_html=True,
    )
    missing = json.loads(ticket.get("missing_fields") or "[]") if ticket.get("missing_fields") else []
    if extraction == "deterministic":
        st.caption(
            "The AI was unavailable or its answer was unusable "
            f"({ticket.get('extraction_reason')}), so the gateway's rule-based fallback "
            "filled only what it could tell for certain. The ticket was still created."
        )
    if missing:
        st.caption("Could not be determined: " + ", ".join(name.replace("_", " ") for name in missing))
    st.markdown(_how_made(ticket), unsafe_allow_html=True)


_PROVIDER_WORDS = {"openai": "Groq (live AI)", "fake": "Simulated AI", "faults": "Fault simulator"}
_REASON_WORDS = {
    "ai_invalid_json": "its answer was not valid ticket data",
    "ai_invalid_schema": "its answer had the wrong fields",
    "ai_empty_summary": "its answer was empty",
    "provider_timeout": "it did not answer in time",
    "provider_unavailable": "it could not be reached",
    "provider_rate_limit": "it was refusing requests (too many)",
    "provider_server_error": "it had a server error",
    "provider_authentication_failed": "it rejected the API key",
    "provider_circuit_open": "it was being skipped after repeated failures",
}


def _how_made(ticket: dict[str, object]) -> str:
    """Step-by-step account of how the gateway produced this ticket."""

    extraction = ticket.get("extraction")
    if extraction == NOT_SUMMARISED:
        steps = [
            "This app tried to send the message to the gateway, but could not reach it.",
            "The message was saved as it is; use <b>Summarise again</b> later.",
        ]
    else:
        tried = [
            _PROVIDER_WORDS.get(name.strip(), name.strip())
            for name in str(ticket.get("providers_tried") or "").split(",")
            if name.strip()
        ]
        answered = _PROVIDER_WORDS.get(str(ticket.get("provider")), ticket.get("provider"))
        reason = _REASON_WORDS.get(
            str(ticket.get("extraction_reason")), str(ticket.get("extraction_reason") or "")
        )
        steps = [
            "This app sent the message to the FailSafe AI Gateway "
            f"(request <code>{html.escape(str(ticket.get('gateway_request') or ''))}</code>).",
        ]
        if len(tried) > 1:
            steps.append(
                f"The gateway tried {html.escape(tried[0])} first; it failed, so the gateway "
                f"moved on to {html.escape(' then '.join(tried[1:]))}."
            )
        elif tried:
            steps.append(f"The gateway asked {html.escape(tried[0])}.")
        if extraction == "provider":
            steps.append(
                f"{html.escape(str(answered))} wrote the ticket fields; the gateway checked "
                "them before passing them on."
            )
        else:
            who = html.escape(str(answered)) if answered else "No AI provider"
            steps.append(
                f"{who} could not be used ({html.escape(reason)}), so the gateway's "
                "rule-based extractor filled in only what the message clearly states."
            )
        steps.append(
            "This app saved the ticket in its own database. The gateway kept only "
            "metadata (no message text)."
        )
    items = "".join(f"<li>{step}</li>" for step in steps)
    return f'<div class="fd-how"><b>How this ticket was made</b><ol>{items}</ol></div>'


def _summarise(client: GatewayClient, message: str, provider: str | None):
    try:
        return client.summarize(message, provider=provider), None
    except GatewayError as error:
        return None, error


def render_report(store: TicketStore, provider: str | None) -> None:
    st.subheader("Ask IT for help")
    st.write(
        "Describe your IT problem in your own words. You don't need any special "
        "format: the AI gateway turns it into a support ticket with a category, "
        "priority and suggested first step."
    )
    example = st.selectbox("Start from an example (optional)", list(EXAMPLES), key="fd_example")
    requester, location, text = EXAMPLES[example]
    with st.form("fd_report_form", clear_on_submit=False):
        columns = st.columns(2)
        requester = columns[0].text_input("Your name (optional)", value=requester, key=f"fd_requester_{example}")
        location = columns[1].text_input("Where are you?", value=location, key=f"fd_location_{example}")
        message = st.text_area(
            "What's the problem?",
            value=text,
            height=140,
            max_chars=8000,
            key=f"fd_message_{example}",
            placeholder="e.g. Teams keeps logging me out every few minutes…",
        )
        submitted = st.form_submit_button("Create ticket", type="primary")
    if not submitted:
        return
    if len(message.strip()) < 10:
        st.warning("Please describe the problem in at least 10 characters.")
        return
    with st.spinner("Sending your message through the AI gateway…"), GatewayClient(
        GATEWAY_URL, api_key=GATEWAY_KEY
    ) as client:
        result, error = _summarise(client, message, provider)
    if error is not None and not error.unreachable:
        st.error(f"The gateway refused the message: {error.message} ({error.code})")
        return
    ticket_id = store.add(message, result, requester=requester, location=location)
    ticket = store.get(ticket_id)
    if result is None:
        st.warning(
            "The AI gateway could not be reached, so your message was saved as it is. "
            "IT support can summarise it later from the Tickets tab."
        )
    elif result.used_ai:
        st.success(f"Ticket #{ticket_id} created and summarised by the AI model.")
    else:
        st.success(
            f"Ticket #{ticket_id} created. The AI was not available, so the gateway's "
            "fallback summarised it."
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
        sum(1 for ticket in open_tickets if ticket.get("priority") in {"high", "critical"}),
    )
    row[2].metric("Summarised by AI", sum(1 for ticket in tickets if ticket["extraction"] == "provider"))
    row[3].metric(
        "Summarised by fallback",
        sum(1 for ticket in tickets if ticket["extraction"] == "deterministic"),
    )
    if not tickets:
        st.info("No tickets yet. Report a problem in the first tab.")
        return

    columns = st.columns(3)
    status_filter = columns[0].selectbox("Status", ["All", *STATUSES], key="fd_status")
    priority_filter = columns[1].selectbox("Priority", ["All", *PRIORITIES], key="fd_priority")
    category_filter = columns[2].selectbox(
        "Category", ["All", *CATEGORIES], format_func=_label, key="fd_category"
    )
    shown = store.list(
        status=None if status_filter == "All" else status_filter,
        priority=None if priority_filter == "All" else priority_filter,
        category=None if category_filter == "All" else category_filter,
    )

    st.markdown("#### Tickets (edit directly in the table)")
    st.caption(
        "Change a category, priority, summary, action, notes or status, then press "
        "“Save changes”. The original message and the AI's audit details stay unchanged."
    )
    rows = [
        {
            "#": ticket["id"],
            "Reported (UTC)": str(ticket["created_at"]).replace("T", " ")[:16],
            "Priority": ticket.get("priority"),
            "Category": ticket.get("category"),
            "Affected system": ticket.get("affected_system"),
            "Summary": ticket.get("summary"),
            "Suggested action": ticket.get("suggested_action"),
            "Notes": ticket.get("notes"),
            "Status": ticket["status"],
            "Summarised by": _summarised_by(ticket),
        }
        for ticket in shown
    ]
    edited = st.data_editor(
        rows,
        hide_index=True,
        width="stretch",
        key="fd_editor",
        disabled=["#", "Reported (UTC)", "Summarised by"],
        column_config={
            "Priority": st.column_config.SelectboxColumn(options=list(PRIORITIES)),
            "Category": st.column_config.SelectboxColumn(options=list(CATEGORIES)),
            "Status": st.column_config.SelectboxColumn(options=list(STATUSES), required=True),
            "Summary": st.column_config.TextColumn(width="large"),
            "Suggested action": st.column_config.TextColumn(width="large"),
        },
    )
    mapping = {
        "Priority": "priority",
        "Category": "category",
        "Affected system": "affected_system",
        "Summary": "summary",
        "Suggested action": "suggested_action",
        "Notes": "notes",
        "Status": "status",
    }
    if st.button("Save changes", type="primary", key="fd_save"):
        saved = 0
        for before, after in zip(rows, edited, strict=True):
            changes = {
                field: after[column] or None
                for column, field in mapping.items()
                if after[column] != before[column]
            }
            if changes:
                store.update(int(after["#"]), changes)
                saved += 1
        if saved:
            st.success(f"Saved changes to {saved} ticket(s).")
        else:
            st.info("Nothing changed.")

    st.markdown("#### Work on one ticket")
    labels = {
        ticket["id"]: f"#{ticket['id']} · {ticket.get('summary') or 'New ticket'} · "
        f"{ticket.get('priority') or 'unknown'} · {ticket['status']}"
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
        st.markdown("**Original message**")
        st.code(str(ticket["message"]), language=None, wrap_lines=True)
        actions = st.columns(3)
        if ticket["status"] == "open":
            if actions[0].button("Close", key="fd_close", width="stretch"):
                store.set_status(ticket["id"], "closed")
                st.rerun()
        elif actions[0].button("Re-open", key="fd_reopen", width="stretch"):
            store.set_status(ticket["id"], "open")
            st.rerun()
        if actions[1].button("Summarise again", key="fd_resummarise", width="stretch", type="primary"):
            with GatewayClient(GATEWAY_URL, api_key=GATEWAY_KEY) as client:
                result, error = _summarise(client, str(ticket["message"]), provider)
            if result is not None:
                store.resummarise(ticket["id"], result)
                st.rerun()
            st.error(f"Still not possible: {error.message if error else 'unknown error'}")
        if actions[2].button("Delete", key="fd_delete", width="stretch"):
            store.delete(ticket["id"])
            st.rerun()


def render_how(provider: str | None) -> None:
    st.subheader("How this application uses the gateway")
    st.write(
        "This Help Desk is an **application**: it has users (office staff and IT "
        "support), a business task (support tickets) and its own data. It does not "
        "contain any AI logic or reliability code. For that it calls the "
        "**FailSafe AI Gateway**, which sits between it and the AI providers."
    )
    layers = [
        ("IT Help Desk (this application)", "#EA580C",
         "Owns the users, the request form, the ticket list and the ticket database "
         "(including the staff member's own words)."),
        ("FailSafe AI Gateway (the middleware)", "#0F766E",
         "Owns reliability: one API, timeouts, retries, budget limit, fallback, answer "
         "checking and a request log with no message text or secrets."),
        ("AI provider", "#0D9488",
         "Owns the intelligence: a real model (Groq) or the offline Simulated AI. "
         "The Help Desk never talks to it directly."),
    ]
    for index, (title, color, body) in enumerate(layers):
        if index:
            st.markdown('<div class="fd-arrow">▼ calls ▼</div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="fd-layer" style="background:{color}"><b>{html.escape(title)}</b>'
            f"<br>{html.escape(body)}</div>",
            unsafe_allow_html=True,
        )
    st.markdown("#### What the Help Desk gets for free from the gateway")
    st.markdown(
        "- **Provider independence:** switching AI company is one setting (try the "
        "sidebar), not a code change.\n"
        "- **Never stuck:** every AI call has a deadline, and temporary failures are retried.\n"
        "- **Still works when the AI is down:** the rule-based fallback creates the ticket, "
        "and the app says so honestly.\n"
        "- **Cost control:** the gateway's budget limit protects the department.\n"
        "- **Evidence:** every request is logged and measured in the gateway's dashboard.\n"
        "- **If even the gateway is down,** the message is saved and can be summarised later."
    )
    st.caption(
        f"Gateway address: {GATEWAY_URL} · AI provider choice: "
        f"{provider or 'gateway default'} · IT Help Desk v{__version__}"
    )


def _login() -> bool:
    """Optional password screen (set SERVICEDESK_PASSWORD when hosted online)."""

    if not APP_PASSWORD and REQUIRE_PASSWORD:
        st.error("SERVICEDESK_PASSWORD must be set: this deployment requires a password.")
        return False
    if not APP_PASSWORD or st.session_state.get("fd_authenticated"):
        return True
    st.markdown(
        '<div class="fd-hero"><h1>IT Help Desk</h1><p>Please sign in.</p></div>',
        unsafe_allow_html=True,
    )
    with st.form("fd_login"):
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if hmac.compare_digest(password.encode("utf-8"), APP_PASSWORD.encode("utf-8")):
                st.session_state["fd_authenticated"] = True
                st.rerun()
            st.error("Wrong password.")
    return False


def main() -> None:
    st.set_page_config(page_title="IT Help Desk", page_icon=":material/support_agent:", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    if not _login():
        return
    store = TicketStore()

    with st.sidebar:
        st.markdown("### :material/support_agent: IT Help Desk")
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
            st.caption("Tickets are still saved and can be summarised later.")
        names = list(PROVIDER_CHOICES)
        preferred = next(
            (index for index, name in enumerate(names) if PROVIDER_CHOICES[name] == PREFERRED_PROVIDER),
            0,
        )
        choice = st.radio(
            "AI provider (chosen in the gateway)",
            names,
            index=preferred,
            key="fd_provider",
            help="The Help Desk only tells the gateway which provider it would like. "
            "Changing this needs no code change: that is provider independence.",
        )
        provider = PROVIDER_CHOICES[choice]

    st.markdown(
        '<div class="fd-hero"><h1>IT Help Desk</h1><p>A separate application that office '
        "staff use to report IT problems. It contains no AI of its own: it sends each "
        "message to the FailSafe AI Gateway and gets back a ticket. The gateway decides "
        "which AI answers and copes when one fails; this app keeps the tickets.</p></div>",
        unsafe_allow_html=True,
    )
    report_tab, tickets_tab, how_tab = st.tabs(
        ["Ask IT for help", "Tickets", "How this app uses the gateway"]
    )
    with report_tab:
        render_report(store, provider)
    with tickets_tab:
        render_tickets(store, provider)
    with how_tab:
        render_how(provider)


main()
