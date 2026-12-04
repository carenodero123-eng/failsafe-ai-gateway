"""Operator changes to gateway behaviour while it runs.

The deployment's configuration (environment variables and the reviewed model
manifest) is the baseline. An administrator can override a small, bounded set
of operational values while the gateway runs: which provider answers by
default, the backup provider, timeouts, retries, the circuit breaker, budget
limits and the rate limit. Consumers keep calling the same API; nothing they
send changes. ``reset`` returns to the baseline.

Overrides live in memory: a restart or redeploy returns to the configured
baseline, so a permanent change still goes through configuration review.
Every change is logged.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import Settings
from app.helpdesk.factory import build_helpdesk_service
from app.reliability.factory import build_provider_router

logger = logging.getLogger("app.runtime")


class RuntimeSettingsUpdate(BaseModel):
    """Values an administrator may change while the gateway runs.

    Omitted fields keep their current value.
    """

    model_config = ConfigDict(extra="forbid")

    default_provider: str | None = Field(default=None, min_length=1, max_length=32)
    secondary_provider: str | None = Field(
        default=None,
        max_length=32,
        description="Backup provider tried after the default one; empty string for none.",
    )
    fallback_enabled: bool | None = Field(
        default=None,
        description="Whether the offline provider answers when every other provider fails.",
    )
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=120.0)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    circuit_failure_threshold: int | None = Field(default=None, ge=1, le=20)
    circuit_recovery_seconds: float | None = Field(default=None, ge=1.0, le=3600.0)
    budget_per_request_usd: Decimal | None = Field(default=None, ge=0, le=1000)
    budget_daily_usd: Decimal | None = Field(default=None, ge=0, le=100_000)
    rate_limit_requests: int | None = Field(default=None, ge=0, le=100_000)

    @model_validator(mode="after")
    def _something_to_change(self) -> RuntimeSettingsUpdate:
        if not self.model_fields_set:
            raise ValueError("send at least one setting to change")
        return self


class RuntimeSettingsError(ValueError):
    """A requested change is inconsistent with the running gateway."""


_FIELD_MAP = {
    "default_provider": "default_provider",
    "secondary_provider": "reliability_secondary_provider",
    "timeout_seconds": "reliability_timeout_seconds",
    "max_attempts": "reliability_max_attempts",
    "circuit_failure_threshold": "reliability_circuit_failure_threshold",
    "circuit_recovery_seconds": "reliability_circuit_recovery_seconds",
    "budget_per_request_usd": "budget_per_request_usd",
    "budget_daily_usd": "budget_daily_usd",
    "rate_limit_requests": "security_rate_limit_requests",
}


class RuntimeControl:
    """Apply, report and reset operator overrides for one application."""

    def __init__(self, app: FastAPI, baseline: Settings) -> None:
        self._app = app
        self._baseline = baseline
        self._overrides: dict[str, Any] = {}

    @property
    def baseline(self) -> Settings:
        return self._baseline

    @property
    def overridden_fields(self) -> tuple[str, ...]:
        return tuple(sorted(self._overrides))

    def apply(self, update: RuntimeSettingsUpdate) -> Settings:
        changes: dict[str, Any] = {}
        for name in update.model_fields_set:
            value = getattr(update, name)
            if name == "fallback_enabled":
                changes["reliability_fallback_provider"] = (
                    self._baseline_fallback() if value else ""
                )
                continue
            if value is None:
                continue
            if name == "secondary_provider":
                value = value.strip()
            changes[_FIELD_MAP[name]] = value

        candidate = {**self._overrides, **changes}
        settings = self._baseline.model_copy(update=candidate)
        self._validate(settings)
        self._install(settings)
        self._overrides = candidate
        logger.warning(
            "runtime.settings_changed",
            extra={
                "event": "runtime.settings_changed",
                "changed": sorted(changes),
                "default_provider": settings.default_provider,
                "secondary_provider": settings.reliability_secondary_provider or None,
                "fallback_provider": settings.reliability_fallback_provider or None,
            },
        )
        return settings

    def reset(self) -> Settings:
        self._install(self._baseline)
        self._overrides = {}
        logger.warning("runtime.settings_reset", extra={"event": "runtime.settings_reset"})
        return self._baseline

    def reset_circuits(self) -> None:
        """Close every circuit breaker (rebuilds the router with current settings)."""

        self._install(self._app.state.settings, fresh_circuits=True)
        logger.warning("runtime.circuits_reset", extra={"event": "runtime.circuits_reset"})

    def _baseline_fallback(self) -> str:
        return self._baseline.reliability_fallback_provider or "fake"

    def _validate(self, settings: Settings) -> None:
        registry = self._app.state.provider_registry
        names = set(registry.names)
        if settings.default_provider not in names:
            raise RuntimeSettingsError(
                f"Provider '{settings.default_provider}' is not available; "
                f"choose one of: {', '.join(sorted(names))}."
            )
        secondary = settings.reliability_secondary_provider.strip()
        if secondary and secondary not in names:
            raise RuntimeSettingsError(f"Backup provider '{secondary}' is not available.")
        if secondary and secondary == settings.default_provider:
            raise RuntimeSettingsError(
                "The backup provider must differ from the default provider."
            )
        fallback = settings.reliability_fallback_provider.strip()
        if fallback and fallback not in names:
            raise RuntimeSettingsError(f"Fallback provider '{fallback}' is not available.")

    def _install(self, settings: Settings, *, fresh_circuits: bool = False) -> None:
        state = self._app.state
        current: Settings = state.settings
        same_circuit_rules = (
            settings.reliability_circuit_failure_threshold
            == current.reliability_circuit_failure_threshold
            and settings.reliability_circuit_recovery_seconds
            == current.reliability_circuit_recovery_seconds
        )
        keep = None if fresh_circuits or not same_circuit_rules else state.provider_router.breakers
        router = build_provider_router(
            settings, state.provider_registry, budget=state.budget_manager, breakers=keep
        )
        state.budget_manager.set_limits(
            per_request_limit_usd=Decimal(settings.budget_per_request_usd),
            daily_limit_usd=Decimal(settings.budget_daily_usd),
            monthly_limit_usd=Decimal(settings.budget_monthly_usd),
        )
        state.rate_limiter.set_limit(
            max_requests=settings.security_rate_limit_requests,
            window_seconds=settings.security_rate_limit_window_seconds,
        )
        state.helpdesk_service = build_helpdesk_service(
            settings, router, state.budget_manager
        )
        state.provider_router = router
        state.settings = settings
