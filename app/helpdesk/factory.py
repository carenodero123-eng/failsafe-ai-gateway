"""Build the help-desk summarizer from application components."""

from __future__ import annotations

from app.budget.manager import BudgetManager
from app.core.config import Settings
from app.helpdesk.service import HelpdeskService
from app.reliability.router import ProviderRouter


def build_helpdesk_service(
    settings: Settings,
    provider_router: ProviderRouter,
    budget_manager: BudgetManager,
) -> HelpdeskService:
    return HelpdeskService(
        settings=settings,
        provider_router=provider_router,
        budget_manager=budget_manager,
    )
