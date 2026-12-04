"""Admin-only operational settings endpoint used by the dashboard."""

from __future__ import annotations

from app.core.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

USER_KEY = "user-key-0123456789abcdef"
ADMIN_KEY = "admin-key-0123456789abcdef"


def _client(**overrides) -> TestClient:
    values = {
        "security_require_auth": True,
        "security_api_keys": USER_KEY,
        "security_admin_api_keys": ADMIN_KEY,
        "database_enabled": False,
        "model_version_manifest": "",
    }
    values.update(overrides)
    return TestClient(create_app(Settings(_env_file=None, **values)))


def test_settings_endpoint_is_admin_only() -> None:
    with _client() as client:
        assert client.get("/api/v1/system/settings").status_code == 401
        forbidden = client.get(
            "/api/v1/system/settings", headers={"Authorization": f"Bearer {USER_KEY}"}
        )
        assert forbidden.status_code == 403
        allowed = client.get(
            "/api/v1/system/settings", headers={"Authorization": f"Bearer {ADMIN_KEY}"}
        )
        assert allowed.status_code == 200


def test_settings_endpoint_reports_limits_without_secrets() -> None:
    with _client(
        reliability_timeout_seconds=7.5,
        reliability_max_attempts=2,
        budget_per_request_usd="0.10",
        budget_daily_usd="5",
        budget_monthly_usd="50",
        security_rate_limit_requests=30,
    ) as client:
        response = client.get(
            "/api/v1/system/settings", headers={"Authorization": f"Bearer {ADMIN_KEY}"}
        )
    body = response.json()
    assert body["reliability"]["timeout_seconds"] == 7.5
    assert body["reliability"]["max_attempts"] == 2
    assert body["reliability"]["fallback_provider"] == "fake"
    assert body["budget"] == {
        "enforcement_enabled": True,
        "per_request_usd": 0.10,
        "daily_usd": 5.0,
        "monthly_usd": 50.0,
        "spent_today_usd": 0.0,
        "reserved_today_usd": 0.0,
        "spent_month_usd": 0.0,
    }
    assert body["rate_limit"]["requests"] == 30
    assert ADMIN_KEY not in response.text and USER_KEY not in response.text
