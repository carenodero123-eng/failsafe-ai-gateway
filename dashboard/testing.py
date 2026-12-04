"""Test-lab engine for the dashboard: suites, scenarios, load tests, API checks.

Everything here is plain Python with no Streamlit import, so it can be unit
tested and reused. The dashboard pages only render what these functions return.

Safety rules:

* Test suites are a fixed catalogue. The dashboard never accepts free-form
  command lines, so a browser user cannot run arbitrary commands.
* Regression baselines are never rewritten from the dashboard
  (``UPDATE_REGRESSION_BASELINES=0`` is forced for every run).
* Output kept in memory is bounded.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ElementTree
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUN_HISTORY_LIMIT = 200
OUTPUT_LINE_LIMIT = 400


def _step_timeout(default: float = 600.0) -> float:
    """Seconds one test step may run (``DASHBOARD_STEP_TIMEOUT_SECONDS``).

    Small hosted instances (Render's free plan has a tenth of a CPU) need
    longer than a laptop to run the full suite.
    """

    raw = os.environ.get("DASHBOARD_STEP_TIMEOUT_SECONDS", "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        return default
    return value if 0 < value <= 7200 else default


STEP_TIMEOUT_SECONDS = _step_timeout()

Outcome = Literal["passed", "failed", "skipped", "error"]

# --------------------------------------------------------------------------
# Catalogue: test suites
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """One command in a suite, always run as ``python -m <module> <args>``."""

    label: str
    module: Literal["pytest", "ruff", "compileall"]
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class Suite:
    key: str
    title: str
    module_tag: str
    description: str
    steps: tuple[Step, ...]


def _pytest(label: str, *args: str) -> Step:
    return Step(label, "pytest", tuple(args))


SUITES: tuple[Suite, ...] = (
    Suite(
        "full",
        "Full test suite",
        "All",
        "Every automated test in the project (about 340 tests, ~25 s).",
        (_pytest("pytest (all tests)"),),
    ),
    Suite(
        "fault_matrix",
        "Fault-injection matrix",
        "M4 · M5",
        "Breaks the provider on purpose (timeouts, 429s, 5xx, bad JSON, "
        "wrong identity…) and checks retries, fallback and logging.",
        (_pytest("fault matrix", "-m", "fault_matrix", "tests/test_fault_matrix.py"),),
    ),
    Suite(
        "regression",
        "Regression & model versions",
        "M5",
        "Golden HTTP contract baselines and the model-version manifest checks "
        "that rerun whenever a model changes.",
        (
            _pytest(
                "regression suite",
                "-m",
                "regression",
                "tests/test_model_versions.py",
                "tests/test_regression.py",
            ),
        ),
    ),
    Suite(
        "reliability",
        "Reliability layer",
        "M4",
        "Timeouts, bounded retries with backoff, circuit breaker and the "
        "provider router.",
        (_pytest("reliability", "tests/test_reliability.py"),),
    ),
    Suite(
        "security_budget",
        "Security & budget",
        "M4 · M6",
        "API keys, admin role, rate limiting, per-request/daily/monthly "
        "budgets and cost calculation.",
        (_pytest("security & budget", "tests/test_security.py", "tests/test_budget.py"),),
    ),
    Suite(
        "helpdesk",
        "Help-desk AI feature",
        "M4",
        "The AI feature itself: strict JSON parsing, schema validation and "
        "deterministic rule-based fallback extraction.",
        (_pytest("help-desk feature", "tests/test_helpdesk.py"),),
    ),
    Suite(
        "providers",
        "Providers & adapters",
        "M4",
        "Provider contract, registry, fake provider and the OpenAI-compatible "
        "adapter (no real network calls).",
        (
            _pytest(
                "providers",
                "tests/test_provider_schemas.py",
                "tests/test_registry.py",
                "tests/test_fake_provider.py",
                "tests/test_openai_provider.py",
                "tests/test_provider_api.py",
            ),
        ),
    ),
    Suite(
        "persistence_monitoring",
        "Persistence & monitoring",
        "M6",
        "Request-log database, history API, P50/P95 latency, cost per "
        "accepted result and Prometheus metrics.",
        (_pytest("persistence & monitoring", "tests/test_persistence.py", "tests/test_monitoring.py"),),
    ),
    Suite(
        "foundation",
        "Foundation",
        "All",
        "Configuration, health checks, logging, secret redaction and the app "
        "factory.",
        (
            _pytest(
                "foundation",
                "tests/test_config.py",
                "tests/test_health.py",
                "tests/test_logging.py",
                "tests/test_sanitize.py",
                "tests/test_app_factory.py",
            ),
        ),
    ),
    Suite(
        "dashboard_deploy",
        "Dashboard & deployment",
        "M5",
        "Dashboard client/UI tests plus Docker, Compose and CI contract tests.",
        (
            _pytest(
                "dashboard & deployment",
                "tests/test_dashboard.py",
                "tests/test_deployment.py",
                "tests/test_ci_quality_gate.py",
            ),
        ),
    ),
    Suite(
        "ci_gate",
        "CI quality gate (local)",
        "M5",
        "The same gate GitHub Actions runs: byte-compile, Ruff lint, full "
        "suite, fault matrix and regression suite, in order.",
        (
            Step("byte-compile", "compileall", ("-q", "app", "dashboard", "tests", "alembic")),
            Step("ruff lint", "ruff", ("check", ".")),
            _pytest("full suite"),
            _pytest("fault matrix", "-m", "fault_matrix", "tests/test_fault_matrix.py"),
            _pytest(
                "regression",
                "-m",
                "regression",
                "tests/test_model_versions.py",
                "tests/test_regression.py",
            ),
        ),
    ),
)

SUITES_BY_KEY = {suite.key: suite for suite in SUITES}

# The four kinds of test the brief names, as selections of the automated suite.
_FM, _OA, _REL_T, _RT = (
    "tests/test_fault_matrix.py", "tests/test_openai_provider.py",
    "tests/test_reliability.py", "tests/test_runtime.py",
)
BRIEF_TESTS: tuple[Suite, ...] = (
    Suite("brief_timeouts", "Timeouts", "M4", "A provider that hangs is cut off at the deadline.",
          (_pytest("timeout tests", _FM, _OA, _REL_T, _RT, "-k", "timeout"),)),
    Suite("brief_bad_json", "Bad JSON", "M4", "An AI answer that is not the required JSON is rejected "
          "and the rule-based fallback fills the fields.",
          (_pytest("bad JSON tests", "tests/test_helpdesk.py", _FM, _OA, _RT, "-k",
                   "invalid_ai_content or invalid_json or malformed_success or bad_output or extraction"),)),
    Suite("brief_rate_limit", "Rate limit", "M4", "A 429 from the provider is retried; too many "
          "requests to the gateway are refused before any cost.",
          (_pytest("rate limit tests", _FM, _OA, "tests/test_security.py", "tests/test_persistence.py", _RT,
                   "-k", "rate_limit or 429 or rate-limit"),)),
    Suite("brief_model_change", "Model change", "M4 / M5", "Unapproved or retired models are refused, "
          "and the regression baselines catch any change in behaviour.",
          (_pytest("model change tests", "tests/test_model_versions.py", "tests/test_regression.py", _RT,
                   "-k", "model or version or manifest or catalog or snapshot or retired"),)),
)
BRIEF_TESTS_BY_KEY = {suite.key: suite for suite in BRIEF_TESTS}

# --------------------------------------------------------------------------
# Catalogue: failure scenarios (each maps to real fault-matrix tests)
# --------------------------------------------------------------------------

_MATRIX = "tests/test_fault_matrix.py"


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    category: str
    injected: str
    expected: str
    why: str
    nodes: tuple[str, ...]


def _retryable(mode: str) -> tuple[str, ...]:
    return (
        f"{_MATRIX}::test_generation_exhaustion_returns_normalized_failure[{mode}]",
        f"{_MATRIX}::test_generation_fallback_recovers_from_provider_fault[{mode}]",
        f"{_MATRIX}::test_helpdesk_degrades_to_deterministic_extraction[{mode}]",
    )


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "timeout",
        "Provider timeout",
        "Provider failures",
        "The provider hangs instead of answering.",
        "The call is cut at the deadline, retried, then the deterministic "
        "fallback answers. Latency stays bounded.",
        "A slow vendor must never freeze the department app.",
        (*_retryable("timeout"), f"{_MATRIX}::test_timeout_fault_is_bounded_and_cancelled"),
    ),
    Scenario(
        "rate_limit",
        "Rate limited (HTTP 429)",
        "Provider failures",
        "The provider replies 429 Too Many Requests.",
        "Bounded retries with backoff; when exhausted, fallback or a clean "
        "normalized 429 error.",
        "Vendors throttle traffic; the gateway must back off, not hammer them.",
        _retryable("rate_limit"),
    ),
    Scenario(
        "server_error",
        "Provider server error (5xx)",
        "Provider failures",
        "The provider returns an internal server error.",
        "Retried, then fallback. The client sees a normal answer flagged as "
        "fallback, or a normalized 502.",
        "Outages happen; the feature should degrade, not crash.",
        _retryable("server_error"),
    ),
    Scenario(
        "unavailable",
        "Provider unavailable (503)",
        "Provider failures",
        "The provider is down for maintenance.",
        "Retried, then fallback answers with the reason recorded.",
        "Planned or unplanned downtime must be survivable.",
        _retryable("unavailable"),
    ),
    Scenario(
        "invalid_response",
        "Garbage response",
        "Provider failures",
        "The provider returns a response that cannot be normalized.",
        "Treated as a retryable provider fault; fallback produces a valid result.",
        "Never pass a vendor's malformed payload on to the application.",
        _retryable("invalid_response"),
    ),
    Scenario(
        "wrong_identity",
        "Wrong provider identity",
        "Provider failures",
        "A result claims to come from a different provider.",
        "Rejected as invalid and counted as a circuit-breaker failure.",
        "Results must be attributable, or cost and audit data become wrong.",
        _retryable("wrong_identity"),
    ),
    Scenario(
        "bad_json",
        "Malformed AI output",
        "AI output quality",
        "The model returns broken JSON, JSON with the wrong fields, or an "
        "empty summary.",
        "Each case gets an explicit extraction reason and the deterministic "
        "extractor fills only what the message really says.",
        "AI output is untrusted input; it is validated before anyone sees it.",
        (
            f"{_MATRIX}::test_provider_output_faults_have_explicit_extraction_outcomes[invalid_json]",
            f"{_MATRIX}::test_provider_output_faults_have_explicit_extraction_outcomes[invalid_schema]",
            f"{_MATRIX}::test_provider_output_faults_have_explicit_extraction_outcomes[empty_summary]",
            f"{_MATRIX}::test_provider_output_faults_have_explicit_extraction_outcomes[valid_control]",
        ),
    ),
    Scenario(
        "circuit_breaker",
        "Circuit breaker opens",
        "Reliability",
        "The provider fails again and again.",
        "After the threshold the circuit opens, calls stop reaching the "
        "provider, and traffic short-circuits to the fallback.",
        "Stops wasting time and money on a provider that is clearly down.",
        (f"{_MATRIX}::test_circuit_breaker_opens_and_stops_attempts",),
    ),
    Scenario(
        "auth_failure",
        "Provider rejects our API key",
        "Reliability",
        "The provider reports an authentication failure.",
        "Not retried (it cannot succeed); generation uses the fallback and "
        "help-desk messages degrade to the rule-based fallback.",
        "A revoked key should not take the feature down.",
        (f"{_MATRIX}::test_provider_authentication_faults_follow_the_reliability_policy",),
    ),
    Scenario(
        "client_errors",
        "Client mistakes are not hidden",
        "Correctness",
        "The caller asks for an unsupported model or an unknown provider.",
        "Returned as 400/404 immediately; fallback does NOT mask the mistake.",
        "Fallback is for provider failures, never for hiding caller bugs.",
        (
            f"{_MATRIX}::test_client_errors_are_not_masked_by_fallback_or_extraction",
            f"{_MATRIX}::test_unknown_provider_is_not_masked",
        ),
    ),
    Scenario(
        "admission",
        "Rejected before the provider",
        "Security",
        "Requests without a valid key, or over the rate limit.",
        "Rejected with 401/429 before any provider is called, and still logged.",
        "Unauthorized traffic must never spend money.",
        (f"{_MATRIX}::test_admission_faults_do_not_reach_the_provider",),
    ),
    Scenario(
        "secret_safety",
        "No secrets or content in logs",
        "Security",
        "Faults carrying prompt text, message text, bearer tokens and secrets.",
        "Only operational metadata is stored; markers never appear in "
        "responses, logs or history.",
        "Request logs must be safe to share with operations staff.",
        (f"{_MATRIX}::test_fault_metadata_is_persisted_without_content_or_secret_leaks",),
    ),
    Scenario(
        "model_change",
        "Model version change",
        "Model changes",
        "The AI model is switched to a new version (v1 → v2).",
        "The model manifest must list it, and the golden regression answers are "
        "compared again. Any difference fails the check, so CI blocks the change.",
        "A provider update must never silently make the answers worse.",
        ("tests/test_model_versions.py", "tests/test_regression.py"),
    ),
    Scenario(
        "healthy_control",
        "Healthy control path",
        "Correctness",
        "No fault at all.",
        "Normal success through the real stack, no fallback used.",
        "Proves the tests detect faults rather than always passing.",
        (f"{_MATRIX}::test_success_control_paths_remain_healthy",),
    ),
)

SCENARIOS_BY_KEY = {scenario.key: scenario for scenario in SCENARIOS}

# --------------------------------------------------------------------------
# Catalogue: the six core features, each with live proof and automated tests
# --------------------------------------------------------------------------

_REL = "tests/test_reliability.py"
_BUDGET = "tests/test_budget.py"


@dataclass(frozen=True)
class Feature:
    key: str
    title: str
    accent: str
    meaning: str
    live: str
    nodes: tuple[str, ...]


FEATURES: tuple[Feature, ...] = (
    Feature(
        "fake",
        "Fake provider",
        "blue",
        "An offline stand-in for a real AI model. It answers instantly, costs "
        "nothing and gives the same answer every time, so tests are repeatable "
        "and the system still works with no internet.",
        "Sends a real request to the running API with provider = fake.",
        ("tests/test_fake_provider.py",),
    ),
    Feature(
        "live",
        "Live provider",
        "violet",
        "A real AI model reached over the internet (Groq, through the "
        "OpenAI-compatible adapter). Same interface as the fake one: the "
        "application cannot tell the difference except by the answer.",
        "Sends a real request with provider = openai and checks the real model "
        "answered (no backup). Needs a Groq key on the gateway.",
        ("tests/test_openai_provider.py",),
    ),
    Feature(
        "timeout",
        "Timeouts",
        "orange",
        "Every call to a provider has a deadline. If the provider hangs, the "
        "call is cut off so the application never freezes waiting for it.",
        "Asks the fault simulator's 'timeout' model, which never answers, and "
        "checks the gateway cut it off and the backup answered.",
        (
            f"{_REL}::test_timeout_manager_converts_deadline_expiry",
            f"{_REL}::test_router_enforces_timeout_then_falls_back",
            f"{_MATRIX}::test_timeout_fault_is_bounded_and_cancelled",
        ),
    ),
    Feature(
        "retries",
        "Retries with backoff",
        "teal",
        "If a provider fails with a temporary error, the gateway tries again a "
        "limited number of times, waiting a little longer each time. Errors that "
        "cannot succeed (like a bad request) are never retried.",
        "Asks the fault simulator's 'flaky' model, which fails once and then "
        "works, and checks one retry recovered it.",
        (
            f"{_REL}::test_retry_policy_backoff_is_exponential_capped_and_jittered",
            f"{_REL}::test_retry_manager_backs_off_then_succeeds",
            f"{_REL}::test_retry_manager_bounds_attempts",
            f"{_REL}::test_retry_manager_stops_immediately_on_non_retryable_error",
            f"{_REL}::test_router_retries_primary_then_succeeds",
            f"{_REL}::test_generation_api_reports_retry_metadata",
        ),
    ),
    Feature(
        "budget",
        "Budget limit",
        "pink",
        "Before any call, the worst-case cost is reserved against a "
        "per-request, daily and monthly limit. If it would go over, the request "
        "is refused with HTTP 402 and no money is spent.",
        "Shows the limits and today's spend from the running service.",
        (
            f"{_BUDGET}::test_per_request_limit_rejects_before_reserving",
            f"{_BUDGET}::test_daily_limit_accounts_for_in_flight_reservations",
            f"{_BUDGET}::test_monthly_limit_is_enforced",
            f"{_BUDGET}::test_concurrent_reservations_cannot_overspend",
            f"{_BUDGET}::test_api_returns_402_when_budget_is_exceeded",
            f"{_BUDGET}::test_budget_error_aborts_chain_without_calling_fallback",
        ),
    ),
    Feature(
        "fallback",
        "Deterministic fallback",
        "green",
        "When the AI fails or its answer is unusable, a rule-based fallback "
        "still produces a result from the same input, and the response says "
        "so. Unknown values stay empty instead of being made up.",
        "Asks the fault simulator's 'bad-output' model, which answers nonsense, "
        "and checks the rule-based fallback filled the fields instead.",
        (
            f"{_REL}::test_router_uses_deterministic_fallback_when_remote_providers_fail",
            f"{_REL}::test_generation_api_reports_fallback_metadata",
            f"{_MATRIX}::test_generation_fallback_recovers_from_provider_fault",
            f"{_MATRIX}::test_helpdesk_degrades_to_deterministic_extraction",
        ),
    ),
)

FEATURES_BY_KEY = {feature.key: feature for feature in FEATURES}

# --------------------------------------------------------------------------
# Running suites
# --------------------------------------------------------------------------


@dataclass
class CaseResult:
    node: str
    file: str
    name: str
    outcome: Outcome
    duration_s: float
    message: str = ""


@dataclass
class StepResult:
    label: str
    exit_code: int
    duration_s: float
    cases: list[CaseResult] = field(default_factory=list)


@dataclass
class RunResult:
    title: str
    started_at: str
    duration_s: float
    steps: list[StepResult]
    output_tail: list[str]

    @property
    def cases(self) -> list[CaseResult]:
        return [case for step in self.steps for case in step.cases]

    @property
    def passed(self) -> bool:
        return all(step.exit_code == 0 for step in self.steps)

    def counts(self) -> dict[str, int]:
        totals = {"passed": 0, "failed": 0, "skipped": 0, "error": 0}
        for case in self.cases:
            totals[case.outcome] += 1
        return totals

    def summary(self) -> dict[str, object]:
        return {
            "title": self.title,
            "started_at": self.started_at,
            "duration_s": round(self.duration_s, 2),
            "result": "pass" if self.passed else "fail",
            **self.counts(),
        }


def tests_available(root: Path = PROJECT_ROOT) -> bool:
    """True when this deployment ships the test suite and pytest."""

    return (root / "tests").is_dir() and importlib.util.find_spec("pytest") is not None


def _node_from_case(classname: str, name: str) -> tuple[str, str]:
    module = classname.replace(".", "/")
    file = f"{module}.py" if module else ""
    return f"{file}::{name}" if file else name, file


def parse_junit(path: Path) -> list[CaseResult]:
    """Parse a pytest JUnit XML report written by this module."""

    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError):
        return []
    results: list[CaseResult] = []
    for case in root.iter("testcase"):
        node, file = _node_from_case(case.get("classname", ""), case.get("name", ""))
        outcome: Outcome = "passed"
        message = ""
        for child in case:
            if child.tag in {"failure", "error", "skipped"}:
                outcome = {"failure": "failed", "error": "error", "skipped": "skipped"}[
                    child.tag
                ]  # type: ignore[assignment]
                message = (child.get("message") or child.text or "").strip()[:500]
                break
        try:
            duration = float(case.get("time", "0") or 0)
        except ValueError:
            duration = 0.0
        results.append(
            CaseResult(node, file, case.get("name", ""), outcome, duration, message)
        )
    return results


_PERCENT = re.compile(r"\[\s*(\d{1,3})%\]\s*$")


def progress_from_line(line: str) -> int | None:
    """Return pytest's ``[ 45%]`` progress value from an output line."""

    match = _PERCENT.search(line)
    return int(match.group(1)) if match else None


# Settings of the running console and gateway that must not leak into a test
# run: the tests build their own configuration.
_DEPLOYMENT_PREFIXES = (
    "DASHBOARD_",
    "OPENAI_",
    "SECURITY_",
    "DATABASE_",
    "RELIABILITY_",
    "BUDGET_",
    "MONITORING_",
    "HELPDESK_",
    "FAKE_PROVIDER_",
    "FAULT_SIMULATOR_",
    "LOG_",
)
_DEPLOYMENT_NAMES = frozenset(
    {"APP_NAME", "ENVIRONMENT", "DEBUG", "API_PREFIX", "DEFAULT_PROVIDER",
     "MODEL_VERSION_MANIFEST", "CORS_ORIGINS", "PORT", "RUN_MIGRATIONS"}
)


def _environment() -> dict[str, str]:
    env = {
        name: value
        for name, value in os.environ.items()
        if name.upper() not in _DEPLOYMENT_NAMES
        and not name.upper().startswith(_DEPLOYMENT_PREFIXES)
    }
    env["UPDATE_REGRESSION_BASELINES"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env.pop("PYTEST_ADDOPTS", None)
    return env


def run_steps(
    title: str,
    steps: Sequence[Step],
    *,
    on_line: Callable[[str], None] | None = None,
    on_step: Callable[[int, Step], None] | None = None,
    root: Path = PROJECT_ROOT,
    python: str = sys.executable,
) -> RunResult:
    """Run catalogue steps one after another and collect structured results."""

    started = time.perf_counter()
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    tail: deque[str] = deque(maxlen=OUTPUT_LINE_LIMIT)
    results: list[StepResult] = []
    with tempfile.TemporaryDirectory(prefix="ai-adapter-tests-") as temp:
        for index, step in enumerate(steps):
            if on_step is not None:
                on_step(index, step)
            junit = Path(temp) / f"step{index}.xml"
            argv = [python, "-m", step.module, *step.args]
            if step.module == "pytest":
                argv = [
                    python,
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    f"--junitxml={junit}",
                    "-o",
                    "junit_family=xunit2",
                    *step.args,
                ]
            header = f"$ {step.label}"
            tail.append(header)
            if on_line is not None:
                on_line(header)
            step_started = time.perf_counter()
            exit_code = _stream(argv, root, tail, on_line)
            cases = parse_junit(junit) if step.module == "pytest" else []
            results.append(
                StepResult(step.label, exit_code, time.perf_counter() - step_started, cases)
            )
    return RunResult(
        title, started_at, time.perf_counter() - started, results, list(tail)
    )


def _stream(
    argv: list[str],
    root: Path,
    tail: deque[str],
    on_line: Callable[[str], None] | None,
) -> int:
    try:
        process = subprocess.Popen(  # noqa: S603 - fixed catalogue argv, no shell
            argv,
            cwd=root,
            env=_environment(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        message = f"Could not start the test process: {type(error).__name__}"
        tail.append(message)
        if on_line is not None:
            on_line(message)
        return 127
    timer = threading.Timer(STEP_TIMEOUT_SECONDS, process.kill)
    timer.start()
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            line = raw.rstrip("\n")[:1000]
            tail.append(line)
            if on_line is not None:
                on_line(line)
        return process.wait()
    finally:
        timer.cancel()


def run_suite(key: str, **kwargs: object) -> RunResult:
    suite = SUITES_BY_KEY.get(key) or BRIEF_TESTS_BY_KEY[key]
    return run_steps(suite.title, suite.steps, **kwargs)  # type: ignore[arg-type]


def run_scenarios(keys: Sequence[str], **kwargs: object) -> RunResult:
    nodes: list[str] = []
    for key in keys:
        for node in SCENARIOS_BY_KEY[key].nodes:
            if node not in nodes:
                nodes.append(node)
    title = (
        SCENARIOS_BY_KEY[keys[0]].title if len(keys) == 1 else f"{len(keys)} failure scenarios"
    )
    return run_steps(title, [_pytest("scenario tests", *nodes)], **kwargs)  # type: ignore[arg-type]


def run_features(keys: Sequence[str], **kwargs: object) -> RunResult:
    nodes: list[str] = []
    for key in keys:
        for node in FEATURES_BY_KEY[key].nodes:
            if node not in nodes:
                nodes.append(node)
    title = FEATURES_BY_KEY[keys[0]].title if len(keys) == 1 else "all feature tests"
    return run_steps(title, [_pytest("feature tests", *nodes)], **kwargs)  # type: ignore[arg-type]


def cases_for(nodes: Sequence[str], cases: Sequence[CaseResult]) -> list[CaseResult]:
    """Cases that belong to the given node ids, files or parametrised tests."""

    wanted = set(nodes)
    return [case for case in cases if _matches(case.node, wanted)]


def nodes_outcome(nodes: Sequence[str], cases: Sequence[CaseResult]) -> Outcome | None:
    """Combine the results of some tests; ``None`` if none of them ran."""

    found = cases_for(nodes, cases)
    if not found:
        return None
    if any(case.outcome in {"failed", "error"} for case in found):
        return "failed"
    if all(case.outcome == "skipped" for case in found):
        return "skipped"
    return "passed"


def scenario_outcome(scenario: Scenario, cases: Sequence[CaseResult]) -> Outcome | None:
    """Combine the results of a scenario's tests; ``None`` if none ran."""

    return nodes_outcome(scenario.nodes, cases)


def _matches(node: str, wanted: set[str]) -> bool:
    if node in wanted:
        return True
    for item in wanted:
        # A whole file (``tests/test_x.py``) covers every test in it.
        if "::" not in item and node.startswith(f"{item}::"):
            return True
        # A test without parameters also covers ``…::test_x[param]``.
        if "::" in item and "[" not in item and node.startswith(f"{item}["):
            return True
    return False


# --------------------------------------------------------------------------
# Run history (local JSON file, summaries only)
# --------------------------------------------------------------------------


RECORD_LIMIT = 1000


def data_dir() -> Path:
    """Where dashboard results are kept (``DASHBOARD_DATA_DIR`` overrides)."""

    override = os.environ.get("DASHBOARD_DATA_DIR", "").strip()
    return Path(override) if override else PROJECT_ROOT / "data"


def records_file(name: str) -> Path:
    if not re.fullmatch(r"[a-z_]{1,40}", name):
        raise ValueError("invalid record store name")
    return data_dir() / f"dashboard_{name}.json"


def load_records(name: str, path: Path | None = None) -> list[dict[str, object]]:
    """Read a local result store (newest first). Missing or broken: empty."""

    try:
        payload = json.loads((path or records_file(name)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in payload if isinstance(item, dict)][:RECORD_LIMIT]


def append_records(
    name: str, rows: Sequence[dict[str, object]], path: Path | None = None
) -> list[dict[str, object]]:
    """Prepend rows to a local result store, keeping the newest 1,000."""

    target = path or records_file(name)
    stored = [*rows, *load_records(name, target)][:RECORD_LIMIT]
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(stored, indent=2, default=str), encoding="utf-8")
    except OSError:
        pass
    return stored


def now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_history(path: Path | None = None) -> list[dict[str, object]]:
    path = path or records_file("test_runs")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in payload if isinstance(item, dict)][:RUN_HISTORY_LIMIT]


def save_run(result: RunResult, path: Path | None = None) -> list[dict[str, object]]:
    path = path or records_file("test_runs")
    history = [result.summary(), *load_history(path)][:RUN_HISTORY_LIMIT]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(history, indent=2), encoding="utf-8")
    except OSError:
        pass
    return history


# --------------------------------------------------------------------------
# Load testing
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LoadSample:
    index: int
    started_s: float
    latency_ms: float
    status_code: int | None
    outcome: Literal["ok", "rate_limited", "error"]
    provider: str | None = None
    fallback: bool = False
    cost_usd: float = 0.0


@dataclass(frozen=True)
class LoadOutcome:
    status_code: int | None
    provider: str | None = None
    fallback: bool = False
    cost_usd: float = 0.0


def classify(status_code: int | None) -> Literal["ok", "rate_limited", "error"]:
    if status_code == 200:
        return "ok"
    if status_code == 429:
        return "rate_limited"
    return "error"


def run_load_test(
    send: Callable[[int], LoadOutcome],
    *,
    total: int,
    concurrency: int,
    on_sample: Callable[[LoadSample], None] | None = None,
) -> list[LoadSample]:
    """Send ``total`` requests with at most ``concurrency`` in flight."""

    if not 1 <= total <= 500 or not 1 <= concurrency <= 50:
        raise ValueError("total must be 1-500 and concurrency 1-50")
    origin = time.perf_counter()

    def one(index: int) -> LoadSample:
        started = time.perf_counter()
        try:
            outcome = send(index)
        except Exception:  # noqa: BLE001 - a load test records, never raises
            outcome = LoadOutcome(None)
        latency = (time.perf_counter() - started) * 1000
        return LoadSample(
            index,
            started - origin,
            latency,
            outcome.status_code,
            classify(outcome.status_code),
            outcome.provider,
            outcome.fallback,
            outcome.cost_usd,
        )

    samples: list[LoadSample] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(one, index) for index in range(total)]
        for future in as_completed(futures):
            sample = future.result()
            samples.append(sample)
            if on_sample is not None:
                on_sample(sample)
    samples.sort(key=lambda item: item.index)
    return samples


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Nearest-rank percentile, the same definition the API reports."""

    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def load_summary(samples: Sequence[LoadSample], elapsed_s: float) -> dict[str, float | int | None]:
    ok = [sample.latency_ms for sample in samples if sample.outcome == "ok"]
    return {
        "requests": len(samples),
        "ok": len(ok),
        "rate_limited": sum(1 for sample in samples if sample.outcome == "rate_limited"),
        "errors": sum(1 for sample in samples if sample.outcome == "error"),
        "fallbacks": sum(1 for sample in samples if sample.fallback),
        "p50_ms": percentile(ok, 50),
        "p95_ms": percentile(ok, 95),
        "p99_ms": percentile(ok, 99),
        "max_ms": max(ok) if ok else None,
        "throughput_rps": len(samples) / elapsed_s if elapsed_s > 0 else None,
        "cost_usd": sum(sample.cost_usd for sample in samples),
    }


# --------------------------------------------------------------------------
# Live API contract checks
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Probe:
    """What a check needs from the API: status, JSON or text, headers."""

    status_code: int
    payload: object
    text: str
    elapsed_ms: float
    headers: dict[str, str] = field(default_factory=dict)


ProbeFn = Callable[..., Probe]


@dataclass
class CheckResult:
    key: str
    title: str
    expectation: str
    outcome: Literal["pass", "fail", "skip"]
    detail: str
    status_code: int | None
    elapsed_ms: float | None

    def as_row(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class Check:
    key: str
    title: str
    expectation: str


CHECKS: tuple[Check, ...] = (
    Check("live", "Service is alive", "GET /health/live → 200, status ok"),
    Check("ready", "Service is ready", "GET /health/ready → 200, every check ok"),
    Check("generate", "Text generation works", "POST /generate (fake) → 200, no fallback"),
    Check("helpdesk", "Help-desk message becomes a ticket", "POST /helpdesk/summarize → 200 with fields"),
    Check("request_id", "Request ID is echoed", "Custom X-Request-ID comes back unchanged"),
    Check("unknown_provider", "Unknown provider is refused", "→ 404 provider_not_found"),
    Check("bad_model", "Unsupported model is refused", "→ 400, not hidden by fallback"),
    Check("invalid_body", "Invalid input is refused", "Empty messages → 422"),
    Check("short_message", "Too-short message is refused", "10-character minimum → 422"),
    Check("history", "Requests are logged", "Generated request appears in /requests"),
    Check("monitoring", "Monitoring summary works", "GET /monitoring/summary → 200"),
    Check("metrics", "Prometheus metrics work", "GET /monitoring/metrics → text exposition"),
    Check("models", "Model catalogue works", "GET /model-versions → 200 (or disabled)"),
    Check("no_leak", "Prompts are never stored", "A secret marker never reaches history/metrics"),
    Check("auth", "Admin endpoints are protected", "No key → 401 when auth is on"),
)


def run_contract_checks(
    probe: ProbeFn,
    *,
    on_result: Callable[[CheckResult], None] | None = None,
) -> list[CheckResult]:
    """Run the fixed battery of black-box checks against a running API.

    ``probe(method, path, *, json=None, origin=False, auth=True, headers=None)``
    performs one HTTP call and returns a :class:`Probe`.
    """

    marker = f"LEAKCHECK{int(time.time() * 1000)}"
    state: dict[str, str] = {}
    results: list[CheckResult] = []

    def record(check: Check, outcome: str, detail: str, response: Probe | None) -> None:
        result = CheckResult(
            check.key,
            check.title,
            check.expectation,
            outcome,  # type: ignore[arg-type]
            detail,
            response.status_code if response else None,
            round(response.elapsed_ms, 1) if response else None,
        )
        results.append(result)
        if on_result is not None:
            on_result(result)

    def payload(response: Probe) -> dict[str, object]:
        return response.payload if isinstance(response.payload, dict) else {}

    def error_code(response: Probe) -> str:
        error = payload(response).get("error")
        return str(error.get("code")) if isinstance(error, dict) else ""

    for check in CHECKS:
        response: Probe | None = None
        try:
            if check.key == "live":
                response = probe("GET", "/health/live", origin=True, auth=False)
                ok = response.status_code == 200 and payload(response).get("status") == "ok"
                record(check, "pass" if ok else "fail", f"status={payload(response).get('status')}", response)
            elif check.key == "ready":
                response = probe("GET", "/health/ready", origin=True, auth=False)
                checks = payload(response).get("checks", {})
                ok = response.status_code == 200 and payload(response).get("status") == "ready"
                record(check, "pass" if ok else "fail", f"checks={checks}", response)
            elif check.key == "generate":
                response = probe(
                    "POST",
                    "/generate",
                    json={
                        "provider": "fake",
                        "messages": [{"role": "user", "content": "contract check"}],
                    },
                )
                body = payload(response)
                state["request_id"] = str(body.get("request_id", ""))
                ok = (
                    response.status_code == 200
                    and body.get("provider") == "fake"
                    and body.get("fallback_used") is False
                )
                record(check, "pass" if ok else "fail", f"provider={body.get('provider')}", response)
            elif check.key == "helpdesk":
                response = probe(
                    "POST",
                    "/helpdesk/summarize",
                    json={
                        "provider": "fake",
                        "message": "The whole office lost Wi-Fi and nobody can reach the internet.",
                    },
                )
                summary = payload(response).get("summary", {})
                ok = response.status_code == 200 and isinstance(summary, dict) and bool(
                    summary.get("category")
                )
                record(
                    check,
                    "pass" if ok else "fail",
                    f"extraction={payload(response).get('extraction')}",
                    response,
                )
            elif check.key == "request_id":
                custom = f"contract-{int(time.time())}"
                response = probe(
                    "POST",
                    "/generate",
                    json={"provider": "fake", "messages": [{"role": "user", "content": "id"}]},
                    headers={"X-Request-ID": custom},
                )
                echoed = response.headers.get("x-request-id", "")
                record(check, "pass" if echoed == custom else "fail", f"echoed={echoed}", response)
            elif check.key == "unknown_provider":
                response = probe(
                    "POST",
                    "/generate",
                    json={"provider": "nosuchprovider", "messages": [{"role": "user", "content": "x"}]},
                )
                ok = response.status_code == 404 and error_code(response) == "provider_not_found"
                record(check, "pass" if ok else "fail", f"code={error_code(response)}", response)
            elif check.key == "bad_model":
                response = probe(
                    "POST",
                    "/generate",
                    json={
                        "provider": "fake",
                        "model": "model-that-does-not-exist",
                        "messages": [{"role": "user", "content": "x"}],
                    },
                )
                ok = response.status_code == 400
                record(check, "pass" if ok else "fail", f"code={error_code(response)}", response)
            elif check.key == "invalid_body":
                response = probe("POST", "/generate", json={"messages": []})
                record(
                    check,
                    "pass" if response.status_code == 422 else "fail",
                    f"code={error_code(response)}",
                    response,
                )
            elif check.key == "short_message":
                response = probe("POST", "/helpdesk/summarize", json={"message": "short"})
                record(
                    check,
                    "pass" if response.status_code == 422 else "fail",
                    f"code={error_code(response)}",
                    response,
                )
            elif check.key == "history":
                response = probe("GET", "/requests", json=None, params={"limit": 50})
                ids = [
                    item.get("request_id")
                    for item in payload(response).get("items", [])
                    if isinstance(item, dict)
                ]
                wanted = state.get("request_id")
                if response.status_code == 503:
                    record(check, "skip", "persistence is disabled", response)
                else:
                    ok = response.status_code == 200 and bool(wanted) and wanted in ids
                    record(check, "pass" if ok else "fail", f"found={wanted in ids}", response)
            elif check.key == "monitoring":
                response = probe("GET", "/monitoring/summary", params={"window": "1h"})
                if response.status_code == 503:
                    record(check, "skip", "monitoring needs the database", response)
                else:
                    totals = payload(response).get("totals", {})
                    requests = totals.get("requests") if isinstance(totals, dict) else None
                    record(
                        check,
                        "pass" if response.status_code == 200 else "fail",
                        f"requests in last hour={requests}",
                        response,
                    )
            elif check.key == "metrics":
                response = probe("GET", "/monitoring/metrics", text=True)
                ok = response.status_code == 200 and "ai_adapter_" in response.text
                record(check, "pass" if ok else "fail", f"{len(response.text)} characters", response)
            elif check.key == "models":
                response = probe("GET", "/model-versions")
                if response.status_code == 503:
                    record(check, "skip", "model catalogue disabled", response)
                else:
                    count = len(payload(response).get("models", []) or [])
                    record(
                        check,
                        "pass" if response.status_code == 200 else "fail",
                        f"{count} models tracked",
                        response,
                    )
            elif check.key == "no_leak":
                probe(
                    "POST",
                    "/generate",
                    json={"provider": "fake", "messages": [{"role": "user", "content": marker}]},
                )
                history = probe("GET", "/requests", params={"limit": 50})
                metrics = probe("GET", "/monitoring/metrics", text=True)
                leaked = marker in history.text or marker in metrics.text
                response = history
                record(check, "fail" if leaked else "pass", "marker absent" if not leaked else "marker FOUND", response)
            elif check.key == "auth":
                response = probe("GET", "/requests", auth=False, params={"limit": 1})
                if response.status_code == 401:
                    record(check, "pass", "401 without a key", response)
                elif response.status_code == 200:
                    record(check, "skip", "authentication is off in this environment", response)
                else:
                    record(check, "fail", f"unexpected {response.status_code}", response)
        except Exception as error:  # noqa: BLE001 - report, keep going
            record(check, "fail", f"{type(error).__name__}: {str(error)[:120]}", response)
    return results
