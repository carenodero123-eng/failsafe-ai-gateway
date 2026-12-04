"""Request-time model approval.

At start-up the gateway refuses to run with configured models that are not in
the approved list. While it runs, the list can change (an operator retires a
model or approves a new version), so every request is checked as well: the
model a consumer asks for, or the provider's default model, must be in the
list and not retired. Deprecated models still work. Fallback providers are
not checked here: they are the gateway's own safety net.
"""

from __future__ import annotations

from app.model_catalog.errors import ModelNotApprovedError, ModelRetiredError
from app.model_catalog.versions import ModelCatalog, ModelVersion
from app.providers.registry import ProviderRegistry


def ensure_model_approved(
    catalog: ModelCatalog | None,
    registry: ProviderRegistry,
    provider: str,
    model: str | None,
) -> ModelVersion | None:
    """Raise unless ``provider/model`` may serve requests; ``None`` without a catalog."""

    if catalog is None or provider not in registry:
        return None
    selected = registry.get(provider)
    name = model or selected.default_model
    if name not in selected.models:
        # Not offered by the provider at all: the provider's own, more precise
        # "unsupported model" error applies, unchanged.
        return None
    entry = catalog.get(provider, name)
    if entry is None:
        raise ModelNotApprovedError(
            f"Model '{provider}/{name}' is not in the approved model list."
        )
    if entry.status == "retired":
        raise ModelRetiredError(
            f"Model '{provider}/{name}' has been retired and no longer serves requests."
        )
    return entry
