"""Administrative model version inventory endpoint."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from pydantic import ValidationError

from app.api.deps import AdminControlDep, AdminDep, ModelCatalogDep, RegistryDep
from app.api.errors import MODEL_CATALOG_ERROR_RESPONSES, SECURITY_ERROR_RESPONSES
from app.api.schemas.model_versions import (
    ModelVersionChange,
    ModelVersionCreate,
    ModelVersionItem,
    ModelVersionList,
)
from app.model_catalog.errors import ModelCatalogEditError, ModelCatalogUnavailableError
from app.model_catalog.versions import ModelCatalog, ModelVersion
from app.providers.registry import ProviderRegistry
from app.runtime.models import ModelCatalogEditor, ModelEditRefused

router = APIRouter(prefix="/model-versions", tags=["model-versions"])


@router.get(
    "",
    response_model=ModelVersionList,
    responses={**MODEL_CATALOG_ERROR_RESPONSES, **SECURITY_ERROR_RESPONSES},
    summary="List tracked model versions",
)
async def list_model_versions(
    _admin: AdminDep,
    catalog: ModelCatalogDep,
    registry: RegistryDep,
) -> ModelVersionList:
    if catalog is None:
        raise ModelCatalogUnavailableError()
    return _listing(catalog, registry)


def _listing(catalog: ModelCatalog, registry: ProviderRegistry) -> ModelVersionList:
    configured = {
        (provider.name, model)
        for provider in registry.list_providers()
        for model in provider.models
    }
    return ModelVersionList(
        models=[
            ModelVersionItem(
                provider=entry.provider,
                model=entry.model,
                version=entry.version,
                status=entry.status,
                released_on=entry.released_on,
                notes=entry.notes,
                configured=(entry.provider, entry.model) in configured,
            )
            for entry in catalog.entries
        ]
    )


_EDIT_RESPONSES = {**MODEL_CATALOG_ERROR_RESPONSES, **SECURITY_ERROR_RESPONSES}


def _editor(request: Request) -> ModelCatalogEditor:
    editor: ModelCatalogEditor = request.app.state.model_editor
    if not editor.enabled:
        raise ModelCatalogUnavailableError()
    return editor


def _edit(request: Request, action) -> ModelVersionList:
    editor = _editor(request)
    try:
        catalog = action(editor)
    except (ModelEditRefused, ValidationError, ValueError) as error:
        message = (
            "; ".join(item["msg"] for item in error.errors())
            if isinstance(error, ValidationError)
            else str(error)
        )
        raise ModelCatalogEditError(message) from None
    return _listing(catalog, request.app.state.provider_registry)


@router.post(
    "",
    response_model=ModelVersionList,
    responses=_EDIT_RESPONSES,
    summary="Approve a model while the gateway runs (admin)",
)
async def add_model_version(
    payload: ModelVersionCreate, request: Request, _admin: AdminControlDep
) -> ModelVersionList:
    def action(editor: ModelCatalogEditor) -> ModelCatalog:
        return editor.add(
            ModelVersion(**payload.model_dump(), released_on=date.today())
        )

    return _edit(request, action)


@router.patch(
    "/{provider}/{model:path}",
    response_model=ModelVersionList,
    responses=_EDIT_RESPONSES,
    summary="Change a model's version, status or notes (admin)",
)
async def change_model_version(
    provider: str,
    model: str,
    payload: ModelVersionChange,
    request: Request,
    _admin: AdminControlDep,
) -> ModelVersionList:
    return _edit(
        request,
        lambda editor: editor.change(provider, model, **payload.model_dump(exclude_none=True)),
    )


@router.delete(
    "/{provider}/{model:path}",
    response_model=ModelVersionList,
    responses=_EDIT_RESPONSES,
    summary="Remove a model from the approved list (admin)",
)
async def remove_model_version(
    provider: str, model: str, request: Request, _admin: AdminControlDep
) -> ModelVersionList:
    return _edit(request, lambda editor: editor.remove(provider, model))


@router.post(
    "/reset",
    response_model=ModelVersionList,
    responses=_EDIT_RESPONSES,
    summary="Restore the reviewed manifest (admin)",
)
async def reset_model_versions(request: Request, _admin: AdminControlDep) -> ModelVersionList:
    return _edit(request, lambda editor: editor.reset())
