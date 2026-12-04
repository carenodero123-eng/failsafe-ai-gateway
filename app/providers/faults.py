"""A provider that fails on purpose, for live reliability demonstrations.

Each model of this provider acts out one failure a real AI provider can have.
Sending a request to ``faults/<model>`` through the gateway shows, on the real
running service, what the reliability chain does about it: retries, circuit
breaking, fallback to another provider and, for help-desk requests,
rule-based extraction.

It is registered only when ``FAULT_SIMULATOR_ENABLED`` is true. It contacts no
network service and holds no secrets.
"""

from __future__ import annotations

import asyncio
import itertools
import time
from collections.abc import Sequence

from app.providers.base import AIProvider
from app.providers.errors import (
    ProviderAuthenticationError,
    ProviderInvalidRequestError,
    ProviderInvalidResponseError,
    ProviderRateLimitError,
    ProviderServerError,
    ProviderUnavailableError,
)
from app.providers.schemas import (
    GenerationRequest,
    GenerationResult,
    ProviderHealth,
    TokenUsage,
)

FAULT_MODELS: dict[str, str] = {
    "timeout": "Never answers in time; the gateway's per-attempt timeout fires.",
    "rate-limit": "Answers HTTP 429 (too many requests); retryable.",
    "server-error": "Answers HTTP 500; retryable.",
    "outage": "Cannot be reached at all; retryable, and opens the circuit breaker.",
    "bad-output": "Answers quickly but with text that is not the requested JSON.",
    "wrong-key": "Rejects the API key (HTTP 401); not retryable.",
    "flaky": "Fails every other call, so a single retry recovers.",
    "slow": "Answers correctly after about two seconds.",
}

# Long enough that any sensible gateway timeout fires first.
_HANG_SECONDS = 600.0
_SLOW_SECONDS = 2.0


class FaultSimulatorProvider(AIProvider):
    """Deterministic failure modes selected by model name."""

    def __init__(self, *, name: str = "faults") -> None:
        self._name = name
        self._flaky = itertools.cycle((True, False))

    @property
    def name(self) -> str:
        return self._name

    @property
    def display_name(self) -> str:
        return "Fault simulator"

    @property
    def kind(self) -> str:
        return "simulator"

    @property
    def models(self) -> Sequence[str]:
        return tuple(FAULT_MODELS)

    @property
    def default_model(self) -> str:
        return "outage"

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        mode = request.model
        if mode not in FAULT_MODELS:
            raise ProviderInvalidRequestError(
                f"Model '{mode}' is not supported by provider '{self.name}'.",
                provider=self.name,
            )
        started = time.perf_counter()
        if mode == "timeout":
            await asyncio.sleep(_HANG_SECONDS)
        if mode == "rate-limit":
            raise ProviderRateLimitError(
                "Simulated: the provider is rate limiting requests.", provider=self.name
            )
        if mode == "server-error":
            raise ProviderServerError(
                "Simulated: the provider returned an internal server error.",
                provider=self.name,
            )
        if mode == "outage":
            raise ProviderUnavailableError(
                "Simulated: the provider cannot be reached.", provider=self.name
            )
        if mode == "wrong-key":
            raise ProviderAuthenticationError(
                "Simulated: the provider rejected the API key.", provider=self.name
            )
        if mode == "flaky" and next(self._flaky):
            raise ProviderServerError(
                "Simulated: a one-off provider failure.", provider=self.name
            )
        if mode == "slow":
            await asyncio.sleep(_SLOW_SECONDS)

        if mode == "bad-output":
            content = "Sure! Here is a summary of the problem you described."
        else:
            last = [m.content for m in request.messages if m.role == "user"][-1:]
            content = f"[{self.name}:{mode}] answered: {last[0] if last else ''}"[:400]
        prompt_tokens = sum(len(m.content.split()) for m in request.messages)
        completion_tokens = len(content.split())
        if not content:
            raise ProviderInvalidResponseError("Simulated: empty answer.", provider=self.name)
        return GenerationResult(
            provider=self.name,
            model=mode,
            content=content,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            finish_reason="stop",
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )

    async def healthcheck(self) -> ProviderHealth:
        return ProviderHealth(
            provider=self.name,
            status="degraded",
            latency_ms=0.0,
            detail="Fails on purpose: used to demonstrate the reliability chain.",
        )
