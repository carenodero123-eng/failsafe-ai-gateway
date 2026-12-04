"""Contract checks for the Render Blueprint and its hosted images."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from dashboard.access import (
    AccessConfigurationError,
    configured_password,
    password_matches,
)
from dashboard.config import load_dashboard_settings, with_default_scheme
from servicedesk.gateway import with_default_scheme as servicedesk_scheme

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = (ROOT / "render.yaml").read_text(encoding="utf-8")
DASHBOARD_IMAGE = (ROOT / "deploy" / "dashboard.Dockerfile").read_text(encoding="utf-8")
API_URL = "https://failsafe-gateway-api.onrender.com"
SERVICEDESK_IMAGE = (ROOT / "deploy" / "servicedesk.Dockerfile").read_text(encoding="utf-8")


def _service(name: str) -> str:
    start = BLUEPRINT.index(f"  - type: web\n    name: {name}\n")
    following = BLUEPRINT.find("\n  - type: web\n", start + 1)
    return BLUEPRINT[start:] if following == -1 else BLUEPRINT[start:following]


def _env(block: str, key: str) -> str:
    match = re.search(rf"(?ms)^      - key: {key}\n(.*?)(?=^      - key: |\Z)", block)
    assert match, f"{key} missing"
    return match.group(1)


def test_blueprint_never_references_a_reference() -> None:
    # Render rejects fromService.envVarKey pointing at a variable that is
    # itself a fromService/fromDatabase reference.
    referenced = set(re.findall(r"envVarKey: (\w+)", BLUEPRINT))
    assert referenced
    for key in referenced:
        assert "from" not in _env(BLUEPRINT, key), key


def test_blueprint_defines_database_and_three_web_services() -> None:
    assert "name: failsafe-gateway-db" in BLUEPRINT
    for name in ("failsafe-gateway-api", "failsafe-gateway-console", "failsafe-servicedesk"):
        assert f"name: {name}\n" in BLUEPRINT


def test_each_service_builds_its_own_dockerfile() -> None:
    assert "dockerfilePath: ./Dockerfile" in _service("failsafe-gateway-api")
    assert "dockerfilePath: ./deploy/dashboard.Dockerfile" in _service("failsafe-gateway-console")
    assert "dockerfilePath: ./deploy/servicedesk.Dockerfile" in _service(
        "failsafe-servicedesk"
    )
    # Render cannot pick a stage, so nothing relies on a dockerCommand override.
    assert "dockerCommand" not in BLUEPRINT


def test_api_runs_in_production_with_generated_keys_and_no_secret_values() -> None:
    api = _service("failsafe-gateway-api")
    assert "value: production" in _env(api, "ENVIRONMENT")
    assert "FailSafe AI Gateway" in _env(api, "APP_NAME")
    assert '"true"' in _env(api, "SECURITY_REQUIRE_AUTH")
    assert "generateValue: true" in _env(api, "SECURITY_API_KEYS")
    assert "generateValue: true" in _env(api, "SECURITY_ADMIN_API_KEYS")
    assert "sync: false" in _env(api, "OPENAI_API_KEY")
    assert "property: connectionString" in _env(api, "DATABASE_URL")
    # Render refuses references to references, so nothing reads one.
    assert "GATEWAY_PUBLIC_HOST" not in BLUEPRINT


def test_groq_settings_match_the_groq_manifest() -> None:
    api = _service("failsafe-gateway-api")
    manifest = (ROOT / "config" / "model_versions.groq.json").read_text(encoding="utf-8")
    models = _env(api, "OPENAI_MODELS").split("value:")[1].strip().split(",")
    for model in models:
        assert f'"model": "{model}"' in manifest
    assert "config/model_versions.groq.json" in _env(api, "MODEL_VERSION_MANIFEST")


def test_console_and_help_desk_are_wired_to_the_api_and_password_protected() -> None:
    console = _service("failsafe-gateway-console")
    assert API_URL in _env(console, "DASHBOARD_API_BASE_URL")
    assert "envVarKey: SECURITY_ADMIN_API_KEYS" in _env(console, "DASHBOARD_ADMIN_API_KEY")
    assert "sync: false" in _env(console, "DASHBOARD_PASSWORD")
    assert '"true"' in _env(console, "DASHBOARD_REQUIRE_PASSWORD")

    desk = _service("failsafe-servicedesk")
    assert API_URL in _env(desk, "SERVICEDESK_GATEWAY_URL")
    # The Help Desk is an ordinary consumer: user key, never the admin key.
    assert "envVarKey: SECURITY_API_KEYS" in _env(desk, "SERVICEDESK_API_KEY")
    assert "SECURITY_ADMIN_API_KEYS" not in desk
    assert "sync: false" in _env(desk, "SERVICEDESK_PASSWORD")
    assert '"true"' in _env(desk, "SERVICEDESK_REQUIRE_PASSWORD")


def test_hosted_images_run_as_non_root_and_honour_render_port() -> None:
    for image in (DASHBOARD_IMAGE, SERVICEDESK_IMAGE):
        assert image.startswith("# syntax=docker/dockerfile:1.7")
        assert "USER 10001:10001" in image
        assert "${PORT:-" in image
        assert "--server.address=0.0.0.0" in image


def test_console_image_ships_tests_and_pytest_for_the_test_lab() -> None:
    assert '".[dev]"' in DASHBOARD_IMAGE
    assert "COPY --chown=adapter:adapter . ." in DASHBOARD_IMAGE
    assert "PYTHONPATH=/app" in DASHBOARD_IMAGE
    assert "DASHBOARD_DATA_DIR=/tmp/" in DASHBOARD_IMAGE


def test_help_desk_image_ships_only_its_own_code() -> None:
    assert "COPY --chown=adapter:adapter servicedesk ./servicedesk" in SERVICEDESK_IMAGE
    assert ". ." not in SERVICEDESK_IMAGE
    assert "SERVICEDESK_DB=/tmp/" in SERVICEDESK_IMAGE


@pytest.mark.parametrize("convert", [with_default_scheme, servicedesk_scheme])
def test_bare_render_host_becomes_https(convert) -> None:
    assert convert("failsafe-gateway-api.onrender.com") == "https://failsafe-gateway-api.onrender.com"
    assert convert(" http://127.0.0.1:8000 ") == "http://127.0.0.1:8000"
    assert convert("") == ""


def test_dashboard_settings_accept_a_bare_host() -> None:
    settings = load_dashboard_settings({"DASHBOARD_API_BASE_URL": "api.example.onrender.com"})
    assert settings.api_base_url == "https://api.example.onrender.com"


def test_console_is_open_locally_when_no_password_is_set() -> None:
    assert configured_password({}) is None


def test_console_fails_closed_when_a_password_is_required_but_missing() -> None:
    with pytest.raises(AccessConfigurationError):
        configured_password({"DASHBOARD_REQUIRE_PASSWORD": "true"})


def test_console_rejects_short_passwords() -> None:
    with pytest.raises(AccessConfigurationError):
        configured_password({"DASHBOARD_PASSWORD": "short"})


def test_console_password_is_compared_exactly() -> None:
    password = configured_password({"DASHBOARD_PASSWORD": "correct horse"})
    assert password == "correct horse"
    assert password_matches("correct horse", password)
    assert not password_matches("correct hors", password)
    assert not password_matches("", password)


def test_step_timeout_can_be_raised_for_slow_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    from dashboard import testing

    monkeypatch.setenv("DASHBOARD_STEP_TIMEOUT_SECONDS", "1800")
    assert testing._step_timeout() == 1800
    monkeypatch.setenv("DASHBOARD_STEP_TIMEOUT_SECONDS", "nonsense")
    assert testing._step_timeout() == 600
    monkeypatch.setenv("DASHBOARD_STEP_TIMEOUT_SECONDS", "-5")
    assert testing._step_timeout() == 600


def test_demo_features_are_on_for_the_hosted_gateway() -> None:
    api = _service("failsafe-gateway-api")
    assert '"true"' in _env(api, "FAULT_SIMULATOR_ENABLED")
    assert '"true"' in _env(api, "FAKE_PROVIDER_STRUCTURED_OUTPUT")
    timeout = float(_env(api, "RELIABILITY_TIMEOUT_SECONDS").split('"')[1])
    assert 1 <= timeout <= 15
    console = _service("failsafe-gateway-console")
    assert '"false"' in _env(console, "DASHBOARD_LOCAL_TESTS")
    manifest = (ROOT / "config" / "model_versions.groq.json").read_text(encoding="utf-8")
    assert '"provider": "faults"' in manifest
