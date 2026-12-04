"""Errors raised while building or exposing the model version catalog."""

from __future__ import annotations

from app.core.errors import ApplicationError


class ModelCatalogConfigurationError(ValueError):
    """The configured model version manifest is missing or inconsistent."""


class ModelCatalogUnavailableError(ApplicationError):
    code = "model_catalog_unavailable"
    status_code = 503
    retryable = False

    def __init__(self) -> None:
        super().__init__(
            "The model version catalog is not configured for this deployment."
        )


class ModelNotApprovedError(ApplicationError):
    """The requested model has no entry in the approved model list."""

    code = "model_not_approved"
    status_code = 400
    retryable = False


class ModelRetiredError(ApplicationError):
    """The requested model is in the approved list but marked retired."""

    code = "model_retired"
    status_code = 400
    retryable = False


class ModelCatalogEditError(ApplicationError):
    """An edit to the approved model list was refused."""

    code = "model_catalog_edit_refused"
    status_code = 400
    retryable = False
