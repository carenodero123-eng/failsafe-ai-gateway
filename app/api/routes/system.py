"""Non-secret service metadata for clients and the future dashboard."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import AdminDep, BudgetManagerDep
from app.api.errors import SECURITY_ERROR_RESPONSES
from app.api.schemas.responses import (
    BudgetSettings,
    OperationalSettingsResponse,
    RateLimitSettings,
    ReliabilitySettings,
    SystemInfoResponse,
)
from app.api.utils import uptime_seconds
from app.core.config import Settings

router = APIRouter(tags=["system"])


@router.get("/system/info", response_model=SystemInfoResponse, summary="Service metadata")
async def system_info(request: Request) -> SystemInfoResponse:
    settings: Settings = request.app.state.settings
    return SystemInfoResponse(
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        api_prefix=settings.api_prefix,
        docs_url=request.app.docs_url,
        uptime_seconds=uptime_seconds(request),
    )


@router.get(
    "/system/settings",
    response_model=OperationalSettingsResponse,
    responses=SECURITY_ERROR_RESPONSES,
    summary="Non-secret operational limits (admin)",
)
async def operational_settings(
    request: Request,
    _admin: AdminDep,
    budget: BudgetManagerDep,
) -> OperationalSettingsResponse:
    """Timeouts, retries, circuit breaker, fallback, budget and rate limit.

    Contains no keys, URLs or credentials. Spend figures are the current
    process's budget counters.
    """

    settings: Settings = request.app.state.settings
    snapshot = budget.snapshot()
    return OperationalSettingsResponse(
        default_provider=settings.default_provider,
        reliability=ReliabilitySettings(
            timeout_seconds=settings.reliability_timeout_seconds,
            max_attempts=settings.reliability_max_attempts,
            backoff_base_seconds=settings.reliability_backoff_base_seconds,
            backoff_max_seconds=settings.reliability_backoff_max_seconds,
            jitter_seconds=settings.reliability_jitter_seconds,
            circuit_failure_threshold=settings.reliability_circuit_failure_threshold,
            circuit_recovery_seconds=settings.reliability_circuit_recovery_seconds,
            secondary_provider=settings.reliability_secondary_provider or None,
            fallback_provider=settings.reliability_fallback_provider or None,
        ),
        budget=BudgetSettings(
            enforcement_enabled=settings.budget_enforcement_enabled,
            per_request_usd=float(settings.budget_per_request_usd),
            daily_usd=float(settings.budget_daily_usd),
            monthly_usd=float(settings.budget_monthly_usd),
            spent_today_usd=float(snapshot.spent_today_usd),
            reserved_today_usd=float(snapshot.reserved_today_usd),
            spent_month_usd=float(snapshot.spent_month_usd),
        ),
        rate_limit=RateLimitSettings(
            requests=settings.security_rate_limit_requests,
            window_seconds=settings.security_rate_limit_window_seconds,
        ),
    )
