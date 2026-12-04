"""IT Fault Desk: an example application built on top of the gateway."""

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
from faultdesk.gateway import GatewayClient, GatewayError, StructuredReport
from faultdesk.store import NOT_STRUCTURED, TicketStore
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parent.parent
USER_KEY = "faultdesk-user-key-0123456789"
ADMIN_KEY = "faultdesk-admin-key-0123456789"
REPORT = (
    "Machine: Server rack 2\nFault: Cooling fan failure caused overheating\n"
    "Temperature: 78 C\nDowntime: 45 minutes\nAction taken: Replaced the cooling fan\n"
    "Severity: high"
)


def _result(**overrides) -> StructuredReport:
    values = {
        "summary": {"machine": "Server rack 2", "severity": "high", "temperature": 78.0},
        "extraction": "provider",
        "extraction_reason": None,
        "provider": "openai",
        "providers_tried": ["openai"],
        "missing_fields": ["downtime"],
        "request_id": "req-1",
        "latency_ms": 812.4,
        "cost_usd": 0.0001,
    }
    values.update(overrides)
    return StructuredReport(**values)


# --------------------------------------------------------------------------
# Ticket store: the application's own data
# --------------------------------------------------------------------------


def test_store_keeps_tickets_and_their_structure(tmp_path: Path) -> None:
    store = TicketStore(tmp_path / "desk.db")
    first = store.add("Rack is hot", _result(), reporter=" Amina ", location="Server room")
    second = store.add("Printer jammed again", None)
    ticket = store.get(first)
    assert ticket["machine"] == "Server rack 2"
    assert ticket["reporter"] == "Amina"
    assert ticket["extraction"] == "provider"
    assert json.loads(ticket["missing_fields"]) == ["downtime"]
    assert store.get(second)["extraction"] == NOT_STRUCTURED
    assert [item["id"] for item in store.list()] == [second, first]
    assert [item["id"] for item in store.list(severity="high")] == [first]

    store.set_status(first, "closed")
    assert [item["id"] for item in store.list(status="open")] == [second]
    with pytest.raises(ValueError):
        store.set_status(first, "deleted")

    store.restructure(second, _result(extraction="deterministic", provider="fake"))
    assert store.get(second)["extraction"] == "deterministic"


# --------------------------------------------------------------------------
# Gateway client: the only place the application touches AI
# --------------------------------------------------------------------------


def test_gateway_client_sends_report_and_reads_fields() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "request_id": "abc",
                "summary": {"machine": "Server rack 2", "severity": "high", "extra": "x"},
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
        result = client.structure("Rack is overheating", provider="openai")
    assert result.used_ai and result.summary["machine"] == "Server rack 2"
    assert "extra" not in result.summary
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/api/v1/fault-reports/summarize"
    assert body == {"report": "Rack is overheating", "provider": "openai"}
    assert seen[0].headers["authorization"] == "Bearer key-123"


def test_gateway_client_reports_refusals_and_outages() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": {"code": "validation_error", "message": "Too short"}})

    with GatewayClient("http://gateway", transport=httpx.MockTransport(refuse)) as client:
        with pytest.raises(GatewayError) as refused:
            client.structure("x")
    assert refused.value.code == "validation_error" and not refused.value.unreachable

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with GatewayClient("http://gateway", transport=httpx.MockTransport(down)) as client:
        assert client.is_ready() is False
        with pytest.raises(GatewayError) as unreachable:
            client.structure("Rack is overheating")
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


def _app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gateway: str, key: str | None):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("FAULTDESK_DB", str(tmp_path / "desk.db"))
    monkeypatch.setenv("FAULTDESK_GATEWAY_URL", gateway)
    if key:
        monkeypatch.setenv("FAULTDESK_API_KEY", key)
    else:
        monkeypatch.delenv("FAULTDESK_API_KEY", raising=False)
    at = AppTest.from_file(str(ROOT / "faultdesk" / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception, str(at.exception)
    return at


def test_fault_desk_creates_tickets_through_the_gateway(
    gateway_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    at = _app(monkeypatch, tmp_path, gateway_url, USER_KEY)
    assert any("connected" in item.value for item in at.sidebar.markdown)

    at.selectbox(key="fd_example").set_value("Air conditioning stopped").run()
    at.button[0].click().run()  # the form's "Create ticket" button
    assert not at.exception, str(at.exception)
    # The offline provider's answer is not JSON, so the gateway's fallback structures it.
    assert any("fallback structured it" in item.value for item in at.success)

    store = TicketStore(tmp_path / "desk.db")
    ticket = store.list()[0]
    assert ticket["machine"] == "Air-conditioning unit AC-4"
    assert ticket["severity"] == "medium"
    assert ticket["extraction"] == "deterministic"
    assert ticket["gateway_request"]

    # The gateway logged the request, but not the reporter's words.
    with httpx.Client(base_url=gateway_url, trust_env=False) as http:
        history = http.get(
            "/api/v1/requests", headers={"Authorization": f"Bearer {ADMIN_KEY}"}
        ).text
    assert ticket["gateway_request"] in history
    assert "Compressor stopped" not in history

    metrics = {metric.label: metric.value for metric in at.metric}
    assert metrics["Open tickets"] == "1"


def test_fault_desk_keeps_working_when_the_gateway_is_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    at = _app(monkeypatch, tmp_path, f"http://127.0.0.1:{_free_port()}", None)
    assert any("unreachable" in item.value for item in at.sidebar.markdown)
    at.selectbox(key="fd_example").set_value("Server rack overheating").run()
    at.button[0].click().run()
    assert not at.exception, str(at.exception)
    assert any("could not be reached" in item.value for item in at.warning)
    ticket = TicketStore(tmp_path / "desk.db").list()[0]
    assert ticket["extraction"] == NOT_STRUCTURED
    assert "Server rack 2" in ticket["description"]
