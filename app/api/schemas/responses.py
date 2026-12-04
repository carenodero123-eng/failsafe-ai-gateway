"""Validated response models for health and system endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str
    uptime_seconds: float = Field(ge=0.0)


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, str]


class SystemInfoResponse(BaseModel):
    service: str
    version: str
    environment: str
    api_prefix: str
    docs_url: str | None
    uptime_seconds: float = Field(ge=0.0)


class ReliabilitySettings(BaseModel):
    timeout_seconds: float
    max_attempts: int
    backoff_base_seconds: float
    backoff_max_seconds: float
    jitter_seconds: float
    circuit_failure_threshold: int
    circuit_recovery_seconds: float
    secondary_provider: str | None
    fallback_provider: str | None


class BudgetSettings(BaseModel):
    enforcement_enabled: bool
    per_request_usd: float
    daily_usd: float
    monthly_usd: float
    spent_today_usd: float
    reserved_today_usd: float
    spent_month_usd: float


class RateLimitSettings(BaseModel):
    requests: int
    window_seconds: float


class OperationalSettingsResponse(BaseModel):
    """Non-secret operational limits, for administrators and the dashboard."""

    default_provider: str
    reliability: ReliabilitySettings
    budget: BudgetSettings
    rate_limit: RateLimitSettings
