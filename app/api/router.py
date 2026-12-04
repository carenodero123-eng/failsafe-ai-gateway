"""Versioned API router composition."""

from fastapi import APIRouter

from app.api.routes import (
    generation,
    helpdesk,
    model_versions,
    monitoring,
    providers,
    requests,
    runtime,
    system,
)

api_router = APIRouter()
api_router.include_router(system.router)
api_router.include_router(providers.router)
api_router.include_router(model_versions.router)
api_router.include_router(generation.router)
api_router.include_router(helpdesk.router)
api_router.include_router(requests.router)
api_router.include_router(monitoring.router)
api_router.include_router(runtime.router)
