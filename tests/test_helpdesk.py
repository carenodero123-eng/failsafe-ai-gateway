"""The AI feature: IT help-desk message summarization, fallback and API."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from decimal import Decimal

import pytest
from app.budget.pricing import PricingRates
from app.core.config import Settings
from app.helpdesk.extraction import extract_helpdesk_summary
from app.helpdesk.models import HelpdeskSummary
from app.helpdesk.parsing import HelpdeskSummaryParseError, parse_helpdesk_summary
from app.main import create_app
from app.providers.errors import ProviderUnavailableError
from app.providers.fake import FakeProvider
from app.providers.registry import ProviderRegistry
from app.providers.schemas import GenerationResult, TokenUsage
from fastapi.testclient import TestClient
from pydantic import ValidationError

LABELED_MESSAGE = """Category: Email
Priority: Urgent
System: Outlook
Summary: Outlook will not open after this morning's update
Action: Repair the Office installation"""

PROSE_MESSAGE = (
    "Hi IT, I'm locked out of my account after the password reset and can't "
    "log in. I have a payroll deadline today, please help asap."
)

VAGUE_MESSAGE = "Hello, just checking in about something from last week. Thanks."

VALID_SUMMARY = {
    "category": "email",
    "priority": "high",
    "affected_system": "Outlook",
    "summary": "Outlook will not open after this morning's update",
    "suggested_action": "Repair the Office installation",
}


class _StaticProvider(FakeProvider):
    """Returns a fixed assistant payload with deterministic usage."""

    def __init__(
        self,
        content: str,
        *,
        name: str = "json",
        models: Sequence[str] = ("json-model",),
    ) -> None:
        super().__init__(name=name, models=models)
        self._content = content
        self.calls = 0

    async def generate(self, request):
        self.calls += 1
        if request.model not in self.models:
            from app.providers.errors import ProviderInvalidRequestError

            raise ProviderInvalidRequestError(
                f"Model '{request.model}' is not supported.", provider=self.name
            )
        return GenerationResult(
            provider=self.name,
            model=request.model,
            content=self._content,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            latency_ms=0.1,
        )


class _FailingProvider(FakeProvider):
    def __init__(self, *, name: str = "broken") -> None:
        super().__init__(name=name)
        self.calls = 0

    async def generate(self, request):
        self.calls += 1
        raise ProviderUnavailableError("upstream unavailable", provider=self.name)


def _settings(**overrides) -> Settings:
    values = {
        "security_require_auth": False,
        "reliability_backoff_base_seconds": 0.0,
        "reliability_backoff_max_seconds": 0.0,
        "reliability_jitter_seconds": 0.0,
        "reliability_fallback_provider": "",
        "log_level": "INFO",
        "log_format": "console",
    }
    values.update(overrides)
    return Settings(_env_file=None, environment="test", **values)


def _app(*providers, default_provider: str, **overrides):
    registry = ProviderRegistry()
    for provider in providers:
        registry.register(provider)
    return create_app(_settings(default_provider=default_provider, **overrides), registry=registry)


def _post(client: TestClient, message: str = LABELED_MESSAGE, **extra):
    return client.post("/api/v1/helpdesk/summarize", json={"message": message, **extra})


# --------------------------------------------------------------------------
# Rule-based fallback extraction
# --------------------------------------------------------------------------


def test_extractor_reads_every_explicit_label() -> None:
    summary = extract_helpdesk_summary(LABELED_MESSAGE)

    assert summary.category == "email"
    assert summary.priority == "high"
    assert summary.affected_system == "Outlook"
    assert summary.summary == "Outlook will not open after this morning's update"
    assert summary.suggested_action == "Repair the Office installation"


def test_extractor_handles_plain_messages() -> None:
    summary = extract_helpdesk_summary(PROSE_MESSAGE)

    assert summary.category == "account_access"
    assert summary.priority == "high"
    assert summary.affected_system == "Payroll system"
    assert summary.summary.startswith("Hi IT, I'm locked out of my account")
    assert summary.suggested_action == (
        "Verify the user's identity, then reset the password or unlock the account"
    )


@pytest.mark.parametrize(
    ("message", "category", "priority", "system"),
    [
        ("The whole office lost Wi-Fi, nobody can reach the internet.", "network", "critical", "Wi-Fi"),
        ("Outlook is slow when I open attachments.", "email", "medium", "Outlook"),
        ("Please replace the toner in the printer when you get a chance, no rush.", "printing", "low", "Printer"),
        ("My laptop keyboard stopped working and I cannot work.", "hardware", "high", "Laptop"),
        ("Excel crashes every time I install the update.", "software", None, "Excel"),
        ("The VPN keeps disconnecting from home.", "network", "medium", "VPN"),
    ],
)
def test_extractor_keyword_rules(message: str, category: str, priority: str | None, system: str) -> None:
    summary = extract_helpdesk_summary(message)
    assert summary.category == category
    assert summary.priority == priority
    assert summary.affected_system == system


def test_extractor_leaves_unknown_fields_unknown() -> None:
    summary = extract_helpdesk_summary(VAGUE_MESSAGE)

    assert summary.category is None
    assert summary.priority is None
    assert summary.affected_system is None
    assert summary.suggested_action is None
    # The first sentence is stated in the message, so it is the summary.
    assert summary.summary == "Hello, just checking in about something from last week"


def test_extractor_treats_placeholders_as_unknown() -> None:
    summary = extract_helpdesk_summary(
        "Category: N/A\nPriority: unknown\nSystem: none\nSummary: -\nAction: TBD"
    )
    assert summary.model_dump() == {
        "category": None,
        "priority": None,
        "affected_system": None,
        "summary": None,
        "suggested_action": None,
    }


def test_extractor_ignores_invalid_labels_and_uses_rules() -> None:
    summary = extract_helpdesk_summary(
        "Category: something odd\nPriority: whenever\nThe printer on floor 2 is jamming."
    )
    assert summary.category == "printing"
    assert summary.priority is None


def test_extractor_does_not_match_words_inside_other_words() -> None:
    summary = extract_helpdesk_summary("My email signature is wrong in every message.")
    assert summary.category == "email"
    assert extract_helpdesk_summary("I need a blueprint reviewed").category is None


# --------------------------------------------------------------------------
# Output contract and AI answer checking
# --------------------------------------------------------------------------


def test_summary_model_normalizes_aliases_and_rejects_invalid_shapes() -> None:
    summary = HelpdeskSummary(
        category="Account Access",
        priority="P1",
        affected_system="  'VPN.'  ",
        summary="  Cannot connect.  ",
    )
    assert summary.category == "account_access"
    assert summary.priority == "critical"
    assert summary.affected_system == "VPN"
    assert summary.summary == "Cannot connect"
    assert HelpdeskSummary(category="Wi-Fi").category == "network"

    with pytest.raises(ValidationError):
        HelpdeskSummary(priority="whenever")
    with pytest.raises(ValidationError):
        HelpdeskSummary(category="plumbing")
    with pytest.raises(ValidationError):
        HelpdeskSummary(unexpected="value")


def test_parser_accepts_json_fences_and_surrounding_prose() -> None:
    encoded = json.dumps(VALID_SUMMARY)

    assert parse_helpdesk_summary(encoded).affected_system == "Outlook"
    assert parse_helpdesk_summary(f"```json\n{encoded}\n```").priority == "high"
    assert parse_helpdesk_summary(f"Ticket:\n{encoded}\nDone.").category == "email"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("", "ai_invalid_json"),
        ("I cannot answer that.", "ai_invalid_json"),
        ("{not-json}", "ai_invalid_json"),
        ("[]", "ai_invalid_json"),
        ('{"priority": "whenever"}', "ai_invalid_schema"),
        ('{"category": "plumbing"}', "ai_invalid_schema"),
        ('{"category": "email", "extra": true}', "ai_invalid_schema"),
    ],
)
def test_parser_rejects_invalid_ai_content(content: str, reason: str) -> None:
    with pytest.raises(HelpdeskSummaryParseError) as info:
        parse_helpdesk_summary(content)
    assert info.value.reason == reason


# --------------------------------------------------------------------------
# API: AI answer, fallback paths, refusals
# --------------------------------------------------------------------------


def test_api_returns_validated_provider_summary() -> None:
    provider = _StaticProvider(json.dumps(VALID_SUMMARY))
    with TestClient(_app(provider, default_provider="json")) as client:
        response = _post(client)

    assert response.status_code == 200
    body = response.json()
    assert body["extraction"] == "provider"
    assert body["extraction_reason"] is None
    assert body["summary"] == VALID_SUMMARY
    assert body["missing_fields"] == []
    assert body["selected_provider"] == "json"
    assert body["provider"] == "json"
    assert body["model"] == "json-model"
    assert body["total_tokens"] == 15
    assert body["cost_usd"] == 0.0
    assert body["retry_count"] == 0
    assert body["providers_tried"] == ["json"]


def test_api_falls_back_when_ai_json_is_invalid() -> None:
    provider = _StaticProvider("I am unable to produce JSON.")
    with TestClient(_app(provider, default_provider="json")) as client:
        response = _post(client)

    body = response.json()
    assert response.status_code == 200
    assert body["extraction"] == "deterministic"
    assert body["extraction_reason"] == "ai_invalid_json"
    assert body["summary"]["affected_system"] == "Outlook"
    assert body["provider"] == "json"
    assert body["total_tokens"] == 15


def test_api_falls_back_when_ai_schema_is_invalid() -> None:
    provider = _StaticProvider(json.dumps({"category": "plumbing", "priority": "high"}))
    with TestClient(_app(provider, default_provider="json")) as client:
        response = _post(client, "The VPN keeps disconnecting every few minutes.")

    body = response.json()
    assert response.status_code == 200
    assert body["extraction"] == "deterministic"
    assert body["extraction_reason"] == "ai_invalid_schema"
    # The AI's invalid category is not accepted; the rules decide instead.
    assert body["summary"]["category"] == "network"
    assert body["summary"]["priority"] == "medium"


def test_api_uses_deterministic_data_when_ai_summary_is_empty() -> None:
    provider = _StaticProvider(json.dumps({field: None for field in VALID_SUMMARY}))
    with TestClient(_app(provider, default_provider="json")) as client:
        response = _post(client)

    body = response.json()
    assert body["extraction"] == "deterministic"
    assert body["extraction_reason"] == "ai_empty_summary"
    assert body["summary"]["summary"] == "Outlook will not open after this morning's update"


def test_api_falls_back_to_deterministic_when_provider_chain_fails() -> None:
    broken = _FailingProvider()
    app = _app(broken, default_provider="broken", reliability_max_attempts=1)
    with TestClient(app) as client:
        response = _post(client, PROSE_MESSAGE)

    body = response.json()
    assert response.status_code == 200
    assert body["extraction"] == "deterministic"
    assert body["extraction_reason"] == "provider_unavailable"
    assert body["summary"]["category"] == "account_access"
    assert body["summary"]["priority"] == "high"
    assert body["selected_provider"] == "broken"
    assert body["provider"] is None
    assert body["total_tokens"] == 0
    assert body["providers_tried"] == ["broken"]
    assert body["fallback_used"] is False
    assert broken.calls == 1


def test_api_reports_chain_metadata_after_unusable_fallback_output() -> None:
    broken = _FailingProvider()
    fallback = FakeProvider(name="fake")
    app = _app(
        broken,
        fallback,
        default_provider="broken",
        reliability_fallback_provider="fake",
        reliability_max_attempts=1,
    )
    with TestClient(app) as client:
        response = _post(client, LABELED_MESSAGE)

    body = response.json()
    assert body["extraction"] == "deterministic"
    assert body["extraction_reason"] == "ai_invalid_json"
    assert body["provider"] == "fake"
    assert body["providers_tried"] == ["broken", "fake"]
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "provider_unavailable"
    assert body["summary"]["category"] == "email"


def test_api_uses_default_fake_provider_without_ai() -> None:
    with TestClient(create_app(_settings())) as client:
        response = _post(client, VAGUE_MESSAGE)

    body = response.json()
    assert response.status_code == 200
    assert body["extraction"] == "deterministic"
    assert body["provider"] == "fake"
    assert body["missing_fields"] == [
        "category",
        "priority",
        "affected_system",
        "suggested_action",
    ]


def test_api_rejects_malformed_requests() -> None:
    with TestClient(create_app(_settings())) as client:
        too_short = _post(client, "short")
        blank = _post(client, " " * 10)
        oversized = _post(client, "x" * 8001)
        extra = _post(client, LABELED_MESSAGE, unexpected="value")
        old_field = client.post("/api/v1/helpdesk/summarize", json={"report": LABELED_MESSAGE})

    for response in (too_short, blank, oversized, extra, old_field):
        assert response.status_code == 422


def test_old_fault_report_endpoint_is_gone() -> None:
    with TestClient(create_app(_settings())) as client:
        response = client.post("/api/v1/fault-reports/summarize", json={"report": LABELED_MESSAGE})
    assert response.status_code == 404


def test_api_rejects_unknown_provider_without_fallback() -> None:
    with TestClient(create_app(_settings())) as client:
        response = _post(client, LABELED_MESSAGE, provider="ghost")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "provider_not_found"


def test_api_rejects_unsupported_model_without_fallback() -> None:
    provider = _StaticProvider(json.dumps(VALID_SUMMARY))
    with TestClient(_app(provider, default_provider="json")) as client:
        response = _post(client, LABELED_MESSAGE, model="unknown-model")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "provider_invalid_request"
    assert provider.calls == 1


def test_api_requires_authentication_when_enabled() -> None:
    key = "helpdesk-user-key-1234567890"
    provider = _StaticProvider(json.dumps(VALID_SUMMARY))
    app = _app(provider, default_provider="json", security_require_auth=True, security_api_keys=key)

    with TestClient(app) as client:
        anonymous = _post(client)
        authenticated = client.post(
            "/api/v1/helpdesk/summarize",
            json={"message": LABELED_MESSAGE},
            headers={"Authorization": f"Bearer {key}"},
        )

    assert anonymous.status_code == 401
    assert authenticated.status_code == 200
    assert authenticated.json()["extraction"] == "provider"


def test_api_enforces_budget_before_calling_provider() -> None:
    provider = _StaticProvider(json.dumps(VALID_SUMMARY))
    app = _app(
        provider,
        default_provider="json",
        budget_per_request_usd=Decimal("0.000001"),
        budget_daily_usd=Decimal("1"),
        budget_monthly_usd=Decimal("10"),
        budget_provider_pricing={
            "json": PricingRates(
                input_per_million_usd=Decimal("1"),
                output_per_million_usd=Decimal("1"),
            )
        },
    )
    with TestClient(app) as client:
        response = _post(client)

    assert response.status_code == 402
    assert response.json()["error"]["code"] == "budget_exceeded"
    assert provider.calls == 0


def test_helpdesk_max_tokens_setting_is_bounded() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, helpdesk_max_tokens=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, helpdesk_max_tokens=8193)


def test_api_logs_summary_without_message_content(caplog) -> None:
    caplog.set_level(logging.INFO)
    provider = _StaticProvider(json.dumps(VALID_SUMMARY))
    message = "CONFIDENTIAL-LINE-42: my password for the payroll system stopped working today."

    with TestClient(_app(provider, default_provider="json")) as client:
        response = _post(client, message)

    assert response.status_code == 200
    records = [record for record in caplog.records if record.name == "app.api.helpdesk"]
    assert records
    summary = records[-1]
    assert summary.event == "helpdesk.summary"
    assert summary.extraction == "provider"
    assert summary.provider == "json"
    assert summary.model == "json-model"
    assert summary.total_tokens == 15
    assert summary.missing_field_count == 0
    assert summary.duration_ms >= 0.0
    assert summary.status == "success"

    logged = " ".join(str(record.__dict__) for record in caplog.records)
    assert "CONFIDENTIAL-LINE-42" not in logged
    assert "payroll system stopped" not in logged
