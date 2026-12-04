"""Administrator controls applied while the gateway runs.

These endpoints change operational behaviour (which provider answers,
timeouts, retries, circuit breaker, budget and rate limit) without touching
consumers. Changes are in memory and logged; ``reset`` restores the deployed
configuration.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import AdminControlDep
from app.api.errors import SECURITY_ERROR_RESPONSES
from app.core.config import Settings
from app.core.errors import ApplicationError
from app.runtime.control import (
    RuntimeControl,
    RuntimeSettingsError,
    RuntimeSettingsUpdate,
)

router = APIRouter(prefix="/admin/runtime", tags=["runtime"])


class RuntimeValues(BaseModel):
    default_provider: str
    secondary_provider: str | None
    fallback_provider: str | None
    timeout_seconds: float
    max_attempts: int
    circuit_failure_threshold: int
    circuit_recovery_seconds: float
    budget_per_request_usd: float
    budget_daily_usd: float
    rate_limit_requests: int
    rate_limit_window_seconds: float


class CircuitState(BaseModel):
    provider: str
    state: str
    failure_count: int
    recovery_remaining_seconds: float | None


class RuntimeStatus(BaseModel):
    effective: RuntimeValues
    configured: RuntimeValues
    overridden: list[str]
    providers: list[str]
    circuits: list[CircuitState]


class RuntimeChangeRefused(ApplicationError):
    code = "runtime_change_refused"
    status_code = 400
    retryable = False


def _values(settings: Settings) -> RuntimeValues:
    return RuntimeValues(
        default_provider=settings.default_provider,
        secondary_provider=settings.reliability_secondary_provider.strip() or None,
        fallback_provider=settings.reliability_fallback_provider.strip() or None,
        timeout_seconds=settings.reliability_timeout_seconds,
        max_attempts=settings.reliability_max_attempts,
        circuit_failure_threshold=settings.reliability_circuit_failure_threshold,
        circuit_recovery_seconds=settings.reliability_circuit_recovery_seconds,
        budget_per_request_usd=float(settings.budget_per_request_usd),
        budget_daily_usd=float(settings.budget_daily_usd),
        rate_limit_requests=settings.security_rate_limit_requests,
        rate_limit_window_seconds=settings.security_rate_limit_window_seconds,
    )


_PUBLIC_NAMES = {
    "default_provider": "default_provider",
    "reliability_secondary_provider": "secondary_provider",
    "reliability_fallback_provider": "fallback_enabled",
    "reliability_timeout_seconds": "timeout_seconds",
    "reliability_max_attempts": "max_attempts",
    "reliability_circuit_failure_threshold": "circuit_failure_threshold",
    "reliability_circuit_recovery_seconds": "circuit_recovery_seconds",
    "budget_per_request_usd": "budget_per_request_usd",
    "budget_daily_usd": "budget_daily_usd",
    "security_rate_limit_requests": "rate_limit_requests",
}


def _status(request: Request) -> RuntimeStatus:
    state = request.app.state
    control: RuntimeControl = state.runtime_control
    circuits = []
    for name in state.provider_registry.names:
        snapshot = state.provider_router.circuit_snapshot(name)
        circuits.append(
            CircuitState(
                provider=name,
                state=snapshot.state,
                failure_count=snapshot.failure_count,
                recovery_remaining_seconds=snapshot.recovery_remaining_seconds,
            )
        )
    return RuntimeStatus(
        effective=_values(state.settings),
        configured=_values(control.baseline),
        overridden=sorted({_PUBLIC_NAMES[name] for name in control.overridden_fields}),
        providers=list(state.provider_registry.names),
        circuits=circuits,
    )


@router.get(
    "",
    response_model=RuntimeStatus,
    responses=SECURITY_ERROR_RESPONSES,
    summary="Current and configured operational settings, with circuit states (admin)",
)
async def runtime_status(request: Request, _admin: AdminControlDep) -> RuntimeStatus:
    return _status(request)


@router.patch(
    "",
    response_model=RuntimeStatus,
    responses=SECURITY_ERROR_RESPONSES,
    summary="Change operational settings while the gateway runs (admin)",
)
async def change_runtime_settings(
    update: RuntimeSettingsUpdate, request: Request, _admin: AdminControlDep
) -> RuntimeStatus:
    try:
        request.app.state.runtime_control.apply(update)
    except RuntimeSettingsError as error:
        raise RuntimeChangeRefused(str(error)) from None
    return _status(request)


@router.post(
    "/reset",
    response_model=RuntimeStatus,
    responses=SECURITY_ERROR_RESPONSES,
    summary="Return to the deployed configuration (admin)",
)
async def reset_runtime_settings(request: Request, _admin: AdminControlDep) -> RuntimeStatus:
    request.app.state.runtime_control.reset()
    return _status(request)


@router.post(
    "/circuits/reset",
    response_model=RuntimeStatus,
    responses=SECURITY_ERROR_RESPONSES,
    summary="Close every circuit breaker (admin)",
)
async def reset_circuits(request: Request, _admin: AdminControlDep) -> RuntimeStatus:
    request.app.state.runtime_control.reset_circuits()
    return _status(request)
