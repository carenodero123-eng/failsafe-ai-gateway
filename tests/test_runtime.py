"""Live operator controls, the fault simulator and simulated structured output."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.core.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
ADMIN = {"Authorization": "Bearer admin-key-0123456789abcdef"}
USER = {"Authorization": "Bearer user-key-0123456789abcdef"}
MESSAGE = "Outlook keeps crashing whenever I open an attachment."


def _settings(**overrides) -> Settings:
    values = dict(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        log_format="console",
        security_require_auth=True,
        security_api_keys="user-key-0123456789abcdef",
        security_admin_api_keys="admin-key-0123456789abcdef",
        fault_simulator_enabled=True,
        fake_provider_structured_output=True,
        model_version_manifest=str(ROOT / "config" / "model_versions.groq.json"),
        reliability_timeout_seconds=0.5,
        reliability_backoff_base_seconds=0.0,
        reliability_backoff_max_seconds=0.0,
        reliability_jitter_seconds=0.0,
    )
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def demo():
    with TestClient(create_app(_settings())) as client:
        yield client


def _helpdesk(client: TestClient, **extra) -> dict:
    response = client.post(
        "/api/v1/helpdesk/summarize", json={"message": MESSAGE, **extra}, headers=USER
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- simulated structured output -------------------------------------------


def test_simulated_ai_writes_valid_ticket_json(demo: TestClient) -> None:
    body = _helpdesk(demo, provider="fake")
    assert body["extraction"] == "provider"
    assert body["summary"]["category"] == "email"
    assert body["summary"]["affected_system"] == "Outlook"
    assert body["fallback_used"] is False


def test_structured_output_is_off_by_default() -> None:
    settings = _settings(fake_provider_structured_output=False)
    with TestClient(create_app(settings)) as client:
        assert _helpdesk(client, provider="fake")["extraction"] == "deterministic"


def test_plain_generation_still_echoes(demo: TestClient) -> None:
    response = demo.post(
        "/api/v1/generate",
        json={"messages": [{"role": "user", "content": "hello"}], "provider": "fake"},
        headers=USER,
    )
    assert response.json()["content"] == "[fake:fake-small] hello"


# --- fault simulator -------------------------------------------------------


def test_simulator_is_not_registered_unless_enabled(client) -> None:
    names = [item["name"] for item in client.get("/api/v1/providers").json()]
    assert "faults" not in names


def test_outage_retries_then_falls_back(demo: TestClient) -> None:
    body = _helpdesk(demo, provider="faults", model="outage")
    assert body["providers_tried"] == ["faults", "fake"]
    assert body["retry_count"] >= 2
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "provider_unavailable"


def test_bad_output_triggers_rule_based_extraction(demo: TestClient) -> None:
    body = _helpdesk(demo, provider="faults", model="bad-output")
    assert body["provider"] == "faults"
    assert body["fallback_used"] is False
    assert body["extraction"] == "deterministic"
    assert body["extraction_reason"] == "ai_invalid_json"


def test_wrong_key_is_not_retried(demo: TestClient) -> None:
    body = _helpdesk(demo, provider="faults", model="wrong-key")
    assert body["retry_count"] == 0
    assert body["fallback_reason"] == "provider_authentication_failed"


def test_flaky_provider_recovers_with_one_retry(demo: TestClient) -> None:
    body = _helpdesk(demo, provider="faults", model="flaky")
    assert body["provider"] == "faults"
    assert body["retry_count"] == 1
    assert body["fallback_used"] is False


def test_timeout_fires_at_the_configured_deadline(demo: TestClient) -> None:
    demo.patch("/api/v1/admin/runtime", json={"max_attempts": 1}, headers=ADMIN)
    body = _helpdesk(demo, provider="faults", model="timeout")
    assert body["fallback_reason"] == "provider_timeout"
    assert body["providers_tried"] == ["faults", "fake"]


# --- runtime settings ------------------------------------------------------


def test_runtime_status_requires_admin(demo: TestClient) -> None:
    assert demo.get("/api/v1/admin/runtime").status_code == 401
    assert demo.get("/api/v1/admin/runtime", headers=USER).status_code == 403
    body = demo.get("/api/v1/admin/runtime", headers=ADMIN).json()
    assert body["effective"]["default_provider"] == "fake"
    assert body["overridden"] == []
    assert "faults" in body["providers"]


def test_swapping_the_default_provider_needs_no_consumer_change(demo: TestClient) -> None:
    response = demo.patch(
        "/api/v1/admin/runtime",
        json={"default_provider": "faults", "max_attempts": 1},
        headers=ADMIN,
    )
    assert response.status_code == 200
    assert response.json()["overridden"] == ["default_provider", "max_attempts"]
    body = _helpdesk(demo)  # same request as before: no provider named
    assert body["selected_provider"] == "faults"
    assert body["fallback_used"] is True

    demo.post("/api/v1/admin/runtime/reset", headers=ADMIN)
    assert _helpdesk(demo)["selected_provider"] == "fake"


def test_disabling_fallback_surfaces_the_provider_error(demo: TestClient) -> None:
    demo.patch(
        "/api/v1/admin/runtime",
        json={"fallback_enabled": False, "max_attempts": 1},
        headers=ADMIN,
    )
    response = demo.post(
        "/api/v1/generate",
        json={"messages": [{"role": "user", "content": "hi"}], "provider": "faults", "model": "outage"},
        headers=USER,
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_unavailable"


def test_backup_provider_is_tried_before_the_fallback(demo: TestClient) -> None:
    demo.patch(
        "/api/v1/admin/runtime",
        json={"default_provider": "faults", "secondary_provider": "fake", "fallback_enabled": False},
        headers=ADMIN,
    )
    body = _helpdesk(demo, model="server-error")
    assert body["providers_tried"] == ["faults", "fake"]


def test_invalid_changes_are_refused(demo: TestClient) -> None:
    for payload in (
        {"default_provider": "nobody"},
        {"secondary_provider": "fake"},
        {"timeout_seconds": 0},
        {},
    ):
        response = demo.patch("/api/v1/admin/runtime", json=payload, headers=ADMIN)
        assert response.status_code in (400, 422), payload
    assert demo.get("/api/v1/admin/runtime", headers=ADMIN).json()["overridden"] == []


def test_rate_limit_change_applies_immediately(demo: TestClient) -> None:
    demo.patch("/api/v1/admin/runtime", json={"rate_limit_requests": 2}, headers=ADMIN)
    codes = [
        demo.post("/api/v1/helpdesk/summarize", json={"message": MESSAGE}, headers=USER).status_code
        for _ in range(3)
    ]
    assert codes[-1] == 429


def test_circuit_opens_and_can_be_reset(demo: TestClient) -> None:
    _helpdesk(demo, provider="faults", model="outage")
    circuits = {
        c["provider"]: c for c in demo.get("/api/v1/admin/runtime", headers=ADMIN).json()["circuits"]
    }
    assert circuits["faults"]["state"] == "open"
    reset = demo.post("/api/v1/admin/runtime/circuits/reset", headers=ADMIN).json()
    assert {c["provider"]: c["state"] for c in reset["circuits"]}["faults"] == "closed"


def test_settings_changes_keep_circuit_state(demo: TestClient) -> None:
    _helpdesk(demo, provider="faults", model="outage")
    status = demo.patch("/api/v1/admin/runtime", json={"timeout_seconds": 2}, headers=ADMIN).json()
    assert {c["provider"]: c["state"] for c in status["circuits"]}["faults"] == "open"


# --- approved model list ---------------------------------------------------


def _models(client: TestClient) -> dict[str, dict]:
    listing = client.get("/api/v1/model-versions", headers=ADMIN).json()["models"]
    return {f"{m['provider']}/{m['model']}": m for m in listing}


def test_retired_model_is_refused_then_restored(demo: TestClient) -> None:
    path = "/api/v1/model-versions/faults/slow"
    assert demo.patch(path, json={"status": "retired"}, headers=ADMIN).status_code == 200
    response = demo.post(
        "/api/v1/helpdesk/summarize",
        json={"message": MESSAGE, "provider": "faults", "model": "slow"},
        headers=USER,
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "model_retired"
    assert demo.patch(path, json={"status": "active"}, headers=ADMIN).status_code == 200
    assert _helpdesk(demo, provider="faults", model="flaky")["provider"] == "faults"


def test_removed_model_is_not_approved_until_added_back(demo: TestClient) -> None:
    assert demo.delete("/api/v1/model-versions/fake/fake-large", headers=ADMIN).status_code == 200
    response = demo.post(
        "/api/v1/helpdesk/summarize",
        json={"message": MESSAGE, "provider": "fake", "model": "fake-large"},
        headers=USER,
    )
    assert response.json()["error"]["code"] == "model_not_approved"
    added = demo.post(
        "/api/v1/model-versions",
        json={"provider": "fake", "model": "fake-large", "version": "2.0.0"},
        headers=ADMIN,
    )
    assert added.status_code == 200
    assert _models(demo)["fake/fake-large"]["version"] == "2.0.0"
    assert _helpdesk(demo, provider="fake", model="fake-large")["model"] == "fake-large"


def test_version_change_and_reset(demo: TestClient) -> None:
    demo.patch(
        "/api/v1/model-versions/openai/llama-3.3-70b-versatile",
        json={"version": "groq-2027-01-01"},
        headers=ADMIN,
    )
    assert _models(demo)["openai/llama-3.3-70b-versatile"]["version"] == "groq-2027-01-01"
    demo.post("/api/v1/model-versions/reset", headers=ADMIN)
    assert _models(demo)["openai/llama-3.3-70b-versatile"]["version"] == "groq-2026-11-14"


def test_fallback_default_model_cannot_be_retired(demo: TestClient) -> None:
    response = demo.patch(
        "/api/v1/model-versions/fake/fake-small", json={"status": "retired"}, headers=ADMIN
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "model_catalog_edit_refused"


def test_model_edits_require_admin(demo: TestClient) -> None:
    response = demo.delete("/api/v1/model-versions/fake/fake-large", headers=USER)
    assert response.status_code == 403


def test_operator_controls_still_work_when_rate_limited(demo: TestClient) -> None:
    demo.patch("/api/v1/admin/runtime", json={"rate_limit_requests": 1}, headers=ADMIN)
    demo.get("/api/v1/providers", headers=ADMIN)
    assert demo.get("/api/v1/providers", headers=ADMIN).status_code == 429
    # The control endpoints are exempt, so the operator can undo the change.
    restored = demo.post("/api/v1/admin/runtime/reset", headers=ADMIN)
    assert restored.status_code == 200
    assert restored.json()["effective"]["rate_limit_requests"] == 60
    # They still require the admin key.
    assert demo.post("/api/v1/admin/runtime/reset", headers=USER).status_code == 403
