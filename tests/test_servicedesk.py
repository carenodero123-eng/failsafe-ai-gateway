"""IT Help Desk: an example application built on top of the gateway."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from app.core.config import Settings
from app.main import create_app
from pydantic import SecretStr
from servicedesk.gateway import GatewayClient, GatewayError, TicketFields
from servicedesk.store import NOT_SUMMARISED, TicketStore

ROOT = Path(__file__).resolve().parent.parent
USER_KEY = "servicedesk-user-key-0123456789"
ADMIN_KEY = "servicedesk-admin-key-0123456789"


def _result(**overrides) -> TicketFields:
    values = {
        "fields": {
            "category": "account_access",
            "priority": "high",
            "affected_system": "Payroll system",
            "summary": "User locked out after a password reset",
            "suggested_action": "Unlock the account",
        },
        "extraction": "provider",
        "extraction_reason": None,
        "provider": "openai",
        "providers_tried": ["openai"],
        "missing_fields": [],
        "request_id": "req-1",
        "latency_ms": 812.4,
        "cost_usd": 0.0001,
    }
    values.update(overrides)
    return TicketFields(**values)


# --------------------------------------------------------------------------
# Ticket store: the application's own, editable data
# --------------------------------------------------------------------------


def test_store_keeps_tickets_and_their_fields(tmp_path: Path) -> None:
    store = TicketStore(tmp_path / "desk.db")
    first = store.add("I'm locked out", _result(), requester=" Amina ", location="Floor 2")
    second = store.add("Printer is jamming", None)
    ticket = store.get(first)
    assert ticket["category"] == "account_access"
    assert ticket["requester"] == "Amina"
    assert ticket["extraction"] == "provider"
    assert json.loads(ticket["missing_fields"]) == []
    assert store.get(second)["extraction"] == NOT_SUMMARISED
    assert [item["id"] for item in store.list()] == [second, first]
    assert [item["id"] for item in store.list(priority="high")] == [first]
    assert [item["id"] for item in store.list(category="account_access")] == [first]

    store.resummarise(second, _result(extraction="deterministic", provider="fake"))
    assert store.get(second)["extraction"] == "deterministic"


def test_support_staff_can_edit_close_and_delete_tickets(tmp_path: Path) -> None:
    store = TicketStore(tmp_path / "desk.db")
    ticket_id = store.add("Outlook freezes", _result())
    store.update(ticket_id, {"priority": "low", "notes": "Asked user to restart", "status": "closed"})
    ticket = store.get(ticket_id)
    assert (ticket["priority"], ticket["notes"], ticket["status"]) == (
        "low",
        "Asked user to restart",
        "closed",
    )
    # The original message and AI audit fields cannot be changed.
    with pytest.raises(ValueError):
        store.update(ticket_id, {"message": "rewritten"})
    with pytest.raises(ValueError):
        store.update(ticket_id, {"priority": "whenever"})
    with pytest.raises(ValueError):
        store.set_status(ticket_id, "deleted")
    store.delete(ticket_id)
    assert store.get(ticket_id) is None


# --------------------------------------------------------------------------
# Gateway client: the only place the application touches AI
# --------------------------------------------------------------------------


def test_gateway_client_sends_message_and_reads_fields() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "request_id": "abc",
                "summary": {"category": "network", "priority": "critical", "extra": "x"},
                "extraction": "provider",
                "provider": "openai",
                "providers_tried": ["openai"],
                "missing_fields": [],
                "cost_usd": 0.0002,
            },
        )

    with GatewayClient(
        "http://gateway", api_key="key-123", transport=httpx.MockTransport(handler)
    ) as client:
        result = client.summarize("The office Wi-Fi is down", provider="openai")
    assert result.used_ai and result.fields["category"] == "network"
    assert "extra" not in result.fields
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/api/v1/helpdesk/summarize"
    assert body == {"message": "The office Wi-Fi is down", "provider": "openai"}
    assert seen[0].headers["authorization"] == "Bearer key-123"


def test_gateway_client_reports_refusals_and_outages() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": {"code": "validation_error", "message": "Too short"}})

    with GatewayClient("http://gateway", transport=httpx.MockTransport(refuse)) as client:
        with pytest.raises(GatewayError) as refused:
            client.summarize("x")
    assert refused.value.code == "validation_error" and not refused.value.unreachable

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with GatewayClient("http://gateway", transport=httpx.MockTransport(down)) as client:
        assert client.is_ready() is False
        with pytest.raises(GatewayError) as unreachable:
            client.summarize("The office Wi-Fi is down")
    assert unreachable.value.unreachable


# --------------------------------------------------------------------------
# The application end to end, against a real running gateway
# --------------------------------------------------------------------------


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def gateway_url(tmp_path: Path) -> Iterator[str]:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="ERROR",
        log_format="console",
        database_enabled=True,
        database_url=SecretStr(f"sqlite+aiosqlite:///{(tmp_path / 'gw.db').as_posix()}"),
        database_auto_create=True,
        security_require_auth=True,
        security_api_keys=SecretStr(USER_KEY),
        security_admin_api_keys=SecretStr(ADMIN_KEY),
        security_rate_limit_requests=1000,
        reliability_backoff_base_seconds=0.0,
        reliability_backoff_max_seconds=0.0,
        reliability_jitter_seconds=0.0,
        model_version_manifest=str(ROOT / "config" / "model_versions.json"),
    )
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            log_config=None,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("gateway did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


def _app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gateway: str, key: str | None, password: str = ""):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SERVICEDESK_DB", str(tmp_path / "desk.db"))
    monkeypatch.setenv("SERVICEDESK_GATEWAY_URL", gateway)
    monkeypatch.setenv("SERVICEDESK_PASSWORD", password)
    if key:
        monkeypatch.setenv("SERVICEDESK_API_KEY", key)
    else:
        monkeypatch.delenv("SERVICEDESK_API_KEY", raising=False)
    at = AppTest.from_file(str(ROOT / "servicedesk" / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception, str(at.exception)
    return at


def test_help_desk_creates_tickets_through_the_gateway(
    gateway_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    at = _app(monkeypatch, tmp_path, gateway_url, USER_KEY)
    assert any("connected" in item.value for item in at.sidebar.markdown)

    at.selectbox(key="fd_example").set_value("Office Wi-Fi is down").run()
    at.button[0].click().run()  # the form's "Create ticket" button
    assert not at.exception, str(at.exception)
    # The offline provider's answer is not JSON, so the gateway's fallback summarises it.
    assert any("fallback summarised it" in item.value for item in at.success)

    ticket = TicketStore(tmp_path / "desk.db").list()[0]
    assert ticket["category"] == "network"
    assert ticket["priority"] == "critical"
    assert ticket["affected_system"] == "Wi-Fi"
    assert ticket["extraction"] == "deterministic"
    assert ticket["gateway_request"]

    # The gateway logged the request, but not the staff member's words.
    with httpx.Client(base_url=gateway_url, trust_env=False) as http:
        history = http.get("/api/v1/requests", headers={"Authorization": f"Bearer {ADMIN_KEY}"}).text
    assert ticket["gateway_request"] in history
    assert "shared drive" not in history

    metrics = {metric.label: metric.value for metric in at.metric}
    assert metrics["Open tickets"] == "1"
    assert metrics["Urgent (high/critical)"] == "1"


def test_help_desk_keeps_working_when_the_gateway_is_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    at = _app(monkeypatch, tmp_path, f"http://127.0.0.1:{_free_port()}", None)
    assert any("unreachable" in item.value for item in at.sidebar.markdown)
    at.selectbox(key="fd_example").set_value("Locked out before a deadline").run()
    at.button[0].click().run()
    assert not at.exception, str(at.exception)
    assert any("could not be reached" in item.value for item in at.warning)
    ticket = TicketStore(tmp_path / "desk.db").list()[0]
    assert ticket["extraction"] == NOT_SUMMARISED
    assert "locked out" in ticket["message"]


def test_help_desk_password_screen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    at = _app(monkeypatch, tmp_path, f"http://127.0.0.1:{_free_port()}", None, password="letmein-123")
    assert not at.tabs  # nothing behind the login is shown
    at.text_input[0].input("wrong")
    at.button[0].click().run()
    assert any("Wrong password" in item.value for item in at.error)
    at.text_input[0].input("letmein-123")
    at.button[0].click().run()
    assert not at.exception, str(at.exception)
    assert at.tabs


def test_help_desk_and_console_offer_the_same_examples(monkeypatch: pytest.MonkeyPatch) -> None:
    import ast

    from dashboard.examples import DEFAULT_EXAMPLES

    source = (ROOT / "servicedesk" / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    examples = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "EXAMPLES"
    )
    desk = {name: words for name, (_, _, words) in examples.items() if words}
    assert desk == dict(DEFAULT_EXAMPLES)
