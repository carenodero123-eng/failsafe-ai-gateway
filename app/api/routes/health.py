"""Liveness and readiness probes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, Response, status

from app.api.schemas.responses import HealthResponse, ReadinessResponse
from app.api.utils import uptime_seconds
from app.core.config import Settings

router = APIRouter(tags=["health"])


@router.get("/", summary="Service overview", include_in_schema=False)
async def service_overview(request: Request) -> dict[str, object]:
    """Public landing response, so the bare address does not look broken.

    It names the service and lists its entry points. It reveals nothing a
    caller could not learn from the health probes, and the business
    endpoints it lists still require an API key.
    """

    settings: Settings = request.app.state.settings
    prefix = settings.api_prefix
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "description": (
            "Middleware between applications and AI providers: one stable API "
            "with timeouts, retries, circuit breaking, fallback, budget control "
            "and validated output."
        ),
        "status": {"live": "/health/live", "ready": "/health/ready"},
        "endpoints": {
            "generate": f"POST {prefix}/generate (API key required)",
            "helpdesk_summarize": f"POST {prefix}/helpdesk/summarize (API key required)",
        },
        "docs": None if settings.is_production else "/docs",
    }


@router.get("/health/live", response_model=HealthResponse, summary="Liveness probe")
async def liveness(request: Request) -> HealthResponse:
    settings: Settings = request.app.state.settings
    return HealthResponse(
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        uptime_seconds=uptime_seconds(request),
    )


@router.get("/health/ready", response_model=ReadinessResponse, summary="Readiness probe")
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    checks = {
        "configuration": "ok",
        "logging": "ok" if logging.getLogger().handlers else "degraded",
    }
    if getattr(request.app.state, "model_catalog", None) is not None:
        checks["models"] = "ok"
    request_log_service = getattr(
        request.app.state, "request_log_service", None
    )
    if request_log_service is not None and request_log_service.enabled:
        checks["database"] = (
            "ok" if await request_log_service.ping() else "unavailable"
        )
    ready = all(result == "ok" for result in checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        checks=checks,
    )
