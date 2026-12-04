"""HTTP client for the FailSafe AI Gateway API used by the console.

Monitoring uses the admin ``GET`` endpoints. Demonstrations send requests to
the two business endpoints (``/generate`` and ``/helpdesk/summarize``)
exactly as any client application would. The only admin changes the console
can make are the gateway's live operator controls (provider choice,
timeouts, retries, circuit breaker, budget, rate limit) and edits to the
approved model list, each with a reset to the deployed configuration. It
cannot change keys, URLs, the database or any deployed file.
"""

from __future__ import annotations

import re
import time
from typing import cast

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from dashboard import __version__
from dashboard.config import DashboardConfigurationError, DashboardSettings
from dashboard.metrics import MAX_METRICS_CHARS
from dashboard.models import (
    HealthStatus,
    ModelVersionList,
    MonitoringReport,
    ProviderHealthReport,
    ProviderSummary,
    ReadinessStatus,
    RequestLogPage,
)
from dashboard.testing import Probe

_PROVIDER = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_KEPT_HEADERS = ("x-request-id", "x-ratelimit-limit", "x-ratelimit-remaining", "retry-after")
_WRITE_PATHS = frozenset({"/generate", "/helpdesk/summarize"})
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
# The admin changes the console may make: live operator controls and the
# approved model list. Anything else is refused before a request is sent.
_CONTROL_PATHS = (
    ("PATCH", re.compile(r"^/admin/runtime$")),
    ("POST", re.compile(r"^/admin/runtime/(reset|circuits/reset)$")),
    ("POST", re.compile(r"^/model-versions(/reset)?$")),
    ("PATCH", re.compile(r"^/model-versions/[a-z][a-z0-9_-]{0,31}/[A-Za-z0-9._/-]{1,100}$")),
    ("DELETE", re.compile(r"^/model-versions/[a-z][a-z0-9_-]{0,31}/[A-Za-z0-9._/-]{1,100}$")),
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
_WINDOWS = frozenset({"15m", "1h", "6h", "24h", "7d", "30d"})
_KINDS = frozenset({"generation", "helpdesk"})
_STATUSES = frozenset({"success", "degraded", "error"})


class DashboardApiError(Exception):
    """A safe, displayable API failure with no credentials or raw payloads."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        super().__init__(message)


def _safe_message(value: str) -> str:
    text = " ".join(_CONTROL.sub(" ", value).split())
    return text[:300] or "The FailSafe AI Gateway API returned an error."


def _response_error(response: httpx.Response) -> DashboardApiError:
    code = "http_error"
    message = f"FailSafe AI Gateway API returned HTTP {response.status_code}."
    retryable = response.status_code in _RETRYABLE_STATUS
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            candidate_code = error.get("code")
            if isinstance(candidate_code, str) and _CODE.fullmatch(candidate_code):
                code = candidate_code
            candidate_message = error.get("message")
            if isinstance(candidate_message, str) and candidate_message.strip():
                message = _safe_message(candidate_message)
            retryable = bool(error.get("retryable", retryable))
        detail = payload.get("detail")
        if isinstance(detail, list) and detail:
            code = "invalid_request"
            parts = []
            for item in detail[:3]:
                if isinstance(item, dict) and isinstance(item.get("msg"), str):
                    field = ".".join(str(x) for x in item.get("loc", [])[1:])
                    parts.append(f"{field}: {item['msg']}" if field else item["msg"])
            if parts:
                message = _safe_message("; ".join(parts))
    return DashboardApiError(
        code,
        message,
        status_code=response.status_code,
        retryable=retryable,
    )


def _invalid_response() -> DashboardApiError:
    return DashboardApiError(
        "invalid_response",
        "The FailSafe AI Gateway API returned an unexpected response.",
    )


def _model[ModelT: BaseModel](model_type: type[ModelT], payload: object) -> ModelT:
    try:
        return model_type.model_validate(payload)
    except ValidationError:
        raise _invalid_response() from None


def _invalid_filter(message: str) -> DashboardApiError:
    return DashboardApiError("invalid_request", message)


class ApiClient:
    """Small read-only client with explicit redirect and error handling."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._client = httpx.Client(
            timeout=settings.request_timeout_seconds,
            trust_env=settings.trust_env,
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": f"ai-adapter-dashboard/{__version__}"},
        )

    def __enter__(self) -> ApiClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _headers(self, *, auth: bool, text: bool) -> dict[str, str]:
        headers = {"Accept": "text/plain" if text else "application/json"}
        key = self._settings.admin_api_key
        if auth and key is not None:
            headers["Authorization"] = f"Bearer {key.get_secret_value()}"
        return headers

    def _get(
        self,
        path: str,
        *,
        params: dict[str, object] | None = None,
        accept: tuple[int, ...] = (200,),
        auth: bool = True,
        text: bool = False,
        use_prefix: bool = True,
    ) -> object:
        try:
            url = (
                self._settings.api_url(path)
                if use_prefix
                else self._settings.origin_url(path)
            )
        except DashboardConfigurationError:
            raise _invalid_filter("The dashboard API path is invalid.") from None
        try:
            response = self._client.get(
                url,
                params=params,
                headers=self._headers(auth=auth, text=text),
            )
        except httpx.TimeoutException:
            raise DashboardApiError(
                "api_timeout",
                "The FailSafe AI Gateway API did not respond within "
                f"{self._settings.request_timeout_seconds:g} seconds.",
                retryable=True,
            ) from None
        except httpx.HTTPError:
            raise DashboardApiError(
                "api_unreachable",
                "Could not reach the FailSafe AI Gateway API. Check the base URL and "
                "that the service is running.",
                retryable=True,
            ) from None
        if response.status_code not in accept:
            raise _response_error(response)
        if text:
            content_type = (
                response.headers.get("content-type", "").split(";")[0].strip().lower()
            )
            if content_type != "text/plain":
                raise _invalid_response()
            body = response.text
            if len(body) > MAX_METRICS_CHARS:
                raise DashboardApiError(
                    "invalid_response",
                    "The metrics response exceeded the dashboard size limit.",
                )
            return body
        try:
            return response.json()
        except ValueError:
            raise _invalid_response() from None

    def live(self) -> HealthStatus:
        return _model(
            HealthStatus,
            self._get("/health/live", auth=False, use_prefix=False),
        )

    def readiness(self) -> ReadinessStatus:
        return _model(
            ReadinessStatus,
            self._get(
                "/health/ready",
                accept=(200, 503),
                auth=False,
                use_prefix=False,
            ),
        )

    def providers(self) -> list[ProviderSummary]:
        payload = self._get("/providers")
        try:
            return TypeAdapter(list[ProviderSummary]).validate_python(payload)
        except ValidationError:
            raise _invalid_response() from None

    def provider_health(self, provider: str) -> ProviderHealthReport:
        if not _PROVIDER.fullmatch(provider):
            raise _invalid_filter("The provider name is invalid.")
        return _model(
            ProviderHealthReport,
            self._get(f"/providers/{provider}/health"),
        )

    def model_versions(self) -> ModelVersionList:
        return _model(ModelVersionList, self._get("/model-versions"))

    def monitoring_summary(
        self,
        *,
        window: str,
        kind: str | None = None,
        provider: str | None = None,
    ) -> MonitoringReport:
        if window not in _WINDOWS:
            raise _invalid_filter("The monitoring window is invalid.")
        if kind is not None and kind not in _KINDS:
            raise _invalid_filter("The request kind filter is invalid.")
        if provider is not None and not _PROVIDER.fullmatch(provider):
            raise _invalid_filter("The provider filter is invalid.")
        params: dict[str, object] = {"window": window}
        if kind is not None:
            params["kind"] = kind
        if provider is not None:
            params["provider"] = provider
        return _model(
            MonitoringReport,
            self._get("/monitoring/summary", params=params),
        )

    def prometheus_metrics(self) -> str:
        return cast(str, self._get("/monitoring/metrics", text=True))

    def requests(
        self,
        *,
        kind: str | None = None,
        status: str | None = None,
        provider: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> RequestLogPage:
        if kind is not None and kind not in _KINDS:
            raise _invalid_filter("The request kind filter is invalid.")
        if status is not None and status not in _STATUSES:
            raise _invalid_filter("The request status filter is invalid.")
        if provider is not None and not _PROVIDER.fullmatch(provider):
            raise _invalid_filter("The provider filter is invalid.")
        if not 1 <= limit <= 200 or offset < 0:
            raise _invalid_filter("The request paging filter is invalid.")
        params: dict[str, object] = {"limit": limit, "offset": offset}
        if kind is not None:
            params["kind"] = kind
        if status is not None:
            params["status"] = status
        if provider is not None:
            params["provider"] = provider
        return _model(RequestLogPage, self._get("/requests", params=params))

    def operational_settings(self) -> dict[str, object]:
        """Non-secret timeouts, retries, fallback, budget and rate limit."""

        payload = self._get("/system/settings")
        if not isinstance(payload, dict) or not isinstance(payload.get("budget"), dict):
            raise _invalid_response()
        return payload

    # ------------------------------------------------------------------
    # Live operator controls and the approved model list (admin changes).
    # ------------------------------------------------------------------

    def runtime_status(self) -> dict[str, object]:
        payload = self._get("/admin/runtime")
        if not isinstance(payload, dict) or not isinstance(payload.get("effective"), dict):
            raise _invalid_response()
        return payload

    def change_runtime(self, changes: dict[str, object]) -> dict[str, object]:
        return self._control("PATCH", "/admin/runtime", changes)

    def reset_runtime(self) -> dict[str, object]:
        return self._control("POST", "/admin/runtime/reset")

    def reset_circuits(self) -> dict[str, object]:
        return self._control("POST", "/admin/runtime/circuits/reset")

    def add_model(self, entry: dict[str, object]) -> ModelVersionList:
        return _model(ModelVersionList, self._control("POST", "/model-versions", entry))

    def change_model(
        self, provider: str, model: str, changes: dict[str, object]
    ) -> ModelVersionList:
        return _model(
            ModelVersionList,
            self._control("PATCH", self._model_path(provider, model), changes),
        )

    def remove_model(self, provider: str, model: str) -> ModelVersionList:
        return _model(
            ModelVersionList, self._control("DELETE", self._model_path(provider, model))
        )

    def reset_models(self) -> ModelVersionList:
        return _model(ModelVersionList, self._control("POST", "/model-versions/reset"))

    @staticmethod
    def _model_path(provider: str, model: str) -> str:
        if not _PROVIDER.fullmatch(provider) or not _MODEL.fullmatch(model) or ".." in model:
            raise _invalid_filter("The model name is invalid.")
        return f"/model-versions/{provider}/{model}"

    def _control(
        self, method: str, path: str, body: dict[str, object] | None = None
    ) -> dict[str, object]:
        if not any(m == method and rule.fullmatch(path) for m, rule in _CONTROL_PATHS):
            raise _invalid_filter("This change is not allowed from the console.")
        try:
            url = self._settings.api_url(path)
        except DashboardConfigurationError:
            raise _invalid_filter("The dashboard API path is invalid.") from None
        try:
            response = self._client.request(
                method, url, json=body, headers=self._headers(auth=True, text=False)
            )
        except httpx.TimeoutException:
            raise DashboardApiError(
                "api_timeout",
                "The FailSafe AI Gateway API did not respond within "
                f"{self._settings.request_timeout_seconds:g} seconds.",
                retryable=True,
            ) from None
        except httpx.HTTPError:
            raise DashboardApiError(
                "api_unreachable",
                "Could not reach the FailSafe AI Gateway API.",
                retryable=True,
            ) from None
        if response.status_code != 200:
            raise _response_error(response)
        try:
            payload = response.json()
        except ValueError:
            raise _invalid_response() from None
        if not isinstance(payload, dict):
            raise _invalid_response()
        return payload

    # ------------------------------------------------------------------
    # Test lab: raw calls that report any status instead of raising.
    # ------------------------------------------------------------------

    def probe(
        self,
        method: str,
        path: str,
        *,
        json: object | None = None,
        params: dict[str, object] | None = None,
        origin: bool = False,
        auth: bool = True,
        headers: dict[str, str] | None = None,
        text: bool = False,
    ) -> Probe:
        """Send one request and return its status, body and timing.

        Only ``GET`` and the two business ``POST`` endpoints are allowed, and
        the only extra header accepted is a validated ``X-Request-ID``.
        """

        if method not in {"GET", "POST"} or (method == "POST" and path not in _WRITE_PATHS):
            raise _invalid_filter("This request is not allowed from the dashboard.")
        try:
            url = (
                self._settings.origin_url(path)
                if origin
                else self._settings.api_url(path)
            )
        except DashboardConfigurationError:
            raise _invalid_filter("The dashboard API path is invalid.") from None
        request_headers = self._headers(auth=auth, text=text)
        for name, value in (headers or {}).items():
            if name.lower() != "x-request-id" or not _REQUEST_ID.fullmatch(value):
                raise _invalid_filter("Only a valid X-Request-ID header may be added.")
            request_headers["X-Request-ID"] = value
        started = time.perf_counter()
        try:
            response = self._client.request(
                method,
                url,
                json=json,
                params=params,
                headers=request_headers,
            )
        except httpx.TimeoutException:
            raise DashboardApiError(
                "api_timeout",
                "The FailSafe AI Gateway API did not respond within "
                f"{self._settings.request_timeout_seconds:g} seconds.",
                retryable=True,
            ) from None
        except httpx.HTTPError:
            raise DashboardApiError(
                "api_unreachable",
                "Could not reach the FailSafe AI Gateway API. Check the base URL and "
                "that the service is running.",
                retryable=True,
            ) from None
        elapsed_ms = (time.perf_counter() - started) * 1000
        body = response.text[:MAX_METRICS_CHARS]
        payload: object = None
        if "json" in response.headers.get("content-type", ""):
            try:
                payload = response.json()
            except ValueError:
                payload = None
        kept = {
            name: response.headers[name][:128]
            for name in _KEPT_HEADERS
            if name in response.headers
        }
        return Probe(response.status_code, payload, body, elapsed_ms, kept)

    def generate(
        self,
        prompt: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        system: str | None = None,
    ) -> Probe:
        if provider is not None and not _PROVIDER.fullmatch(provider):
            raise _invalid_filter("The provider name is invalid.")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        body: dict[str, object] = {"messages": messages, "temperature": temperature}
        if provider:
            body["provider"] = provider
        if model:
            body["model"] = model
        if max_tokens:
            body["max_tokens"] = max_tokens
        return self.probe("POST", "/generate", json=body)

    def summarize_message(
        self,
        message: str,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> Probe:
        """Send an IT help-desk message to the gateway's AI feature."""

        if provider is not None and not _PROVIDER.fullmatch(provider):
            raise _invalid_filter("The provider name is invalid.")
        body: dict[str, object] = {"message": message}
        if provider:
            body["provider"] = provider
        if model:
            body["model"] = model
        return self.probe("POST", "/helpdesk/summarize", json=body)
