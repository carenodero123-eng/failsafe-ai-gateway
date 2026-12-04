"""Operator edits to the approved model list while the gateway runs.

The reviewed manifest file is the baseline. An administrator can approve a
model, change a version or status (active, deprecated, retired) or remove an
entry; every request is checked against the current list
(:mod:`app.model_catalog.policy`). Edits are in memory and logged, and
``reset`` restores the manifest. A permanent change is made in the manifest
file, which reruns the regression suite in CI.
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import FastAPI

from app.model_catalog.versions import ModelCatalog, ModelStatus, ModelVersion

logger = logging.getLogger("app.runtime.models")


class ModelEditRefused(ValueError):
    """The edit would leave the gateway unable to serve its default route."""


class ModelCatalogEditor:
    def __init__(self, app: FastAPI, baseline: ModelCatalog | None) -> None:
        self._app = app
        self._baseline = baseline

    @property
    def enabled(self) -> bool:
        return self._baseline is not None

    @property
    def current(self) -> ModelCatalog | None:
        return self._app.state.model_catalog

    def add(self, entry: ModelVersion) -> ModelCatalog:
        catalog = self._require()
        registry = self._app.state.provider_registry
        if entry.provider not in registry:
            raise ModelEditRefused(f"Provider '{entry.provider}' is not available.")
        if catalog.get(entry.provider, entry.model) is not None:
            raise ModelEditRefused(
                f"'{entry.provider}/{entry.model}' is already listed; change it instead."
            )
        return self._replace((*catalog.entries, entry), "added", entry)

    def change(
        self,
        provider: str,
        model: str,
        *,
        version: str | None = None,
        status: ModelStatus | None = None,
        notes: str | None = None,
    ) -> ModelCatalog:
        catalog = self._require()
        existing = catalog.get(provider, model)
        if existing is None:
            raise ModelEditRefused(f"'{provider}/{model}' is not in the list.")
        updates: dict[str, object] = {}
        if version is not None:
            updates["version"] = version
            updates["released_on"] = date.today()
        if status is not None:
            updates["status"] = status
        if notes is not None:
            updates["notes"] = notes
        changed = ModelVersion.model_validate({**existing.model_dump(), **updates})
        self._protect_default(changed.provider, changed.model, changed.status)
        entries = tuple(
            changed if (e.provider, e.model) == (provider, model) else e
            for e in catalog.entries
        )
        return self._replace(entries, "changed", changed)

    def remove(self, provider: str, model: str) -> ModelCatalog:
        catalog = self._require()
        existing = catalog.get(provider, model)
        if existing is None:
            raise ModelEditRefused(f"'{provider}/{model}' is not in the list.")
        self._protect_default(provider, model, None)
        entries = tuple(
            e for e in catalog.entries if (e.provider, e.model) != (provider, model)
        )
        if not entries:
            raise ModelEditRefused("The approved list cannot be empty.")
        return self._replace(entries, "removed", existing)

    def reset(self) -> ModelCatalog:
        catalog = self._require()
        self._app.state.model_catalog = self._baseline
        logger.warning("runtime.models_reset", extra={"event": "runtime.models_reset"})
        return self._baseline or catalog

    def _protect_default(self, provider: str, model: str, status: ModelStatus | None) -> None:
        """Keep the safety net: the offline fallback's default model stays usable."""

        state = self._app.state
        fallback = state.settings.reliability_fallback_provider.strip()
        if not fallback or provider != fallback:
            return
        if model == state.provider_registry.get(fallback).default_model and status != "active":
            raise ModelEditRefused(
                f"'{provider}/{model}' is the fallback's default model and must stay active."
            )

    def _require(self) -> ModelCatalog:
        catalog = self.current
        if catalog is None or self._baseline is None:
            raise ModelEditRefused("Model version management is not enabled.")
        return catalog

    def _replace(self, entries, action: str, entry: ModelVersion) -> ModelCatalog:
        catalog = ModelCatalog(entries)
        self._app.state.model_catalog = catalog
        logger.warning(
            "runtime.model_changed",
            extra={
                "event": "runtime.model_changed",
                "action": action,
                "provider": entry.provider,
                "model": entry.model,
                "version": entry.version,
                "status": entry.status,
            },
        )
        return catalog
