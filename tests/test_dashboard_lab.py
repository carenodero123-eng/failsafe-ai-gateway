"""Dashboard test lab: catalogues, pytest runner, load engine, client probes."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
import pytest
from dashboard import testing
from dashboard.client import ApiClient, DashboardApiError
from dashboard.config import DashboardSettings
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parent.parent
KEY = "lab-admin-key-0123456789abcdef"


def _settings() -> DashboardSettings:
    return DashboardSettings(
        api_base_url="http://127.0.0.1:8000", admin_api_key=SecretStr(KEY)
    )


# --------------------------------------------------------------------------
# Catalogues point at real files and real tests
# --------------------------------------------------------------------------


def test_suite_catalogue_references_existing_test_files() -> None:
    assert len({suite.key for suite in testing.SUITES}) == len(testing.SUITES)
    for suite in testing.SUITES:
        assert suite.steps, suite.key
        for step in suite.steps:
            assert step.module in {"pytest", "ruff", "compileall"}
            for arg in step.args:
                if arg.startswith("tests/"):
                    assert (ROOT / arg).is_file(), arg


def _assert_nodes_exist(nodes: tuple[str, ...]) -> None:
    for node in nodes:
        path, _, name = node.partition("::")
        file = ROOT / path
        assert file.is_file(), node
        if name:
            source = file.read_text(encoding="utf-8")
            functions = set(re.findall(r"^(?:async )?def (test_\w+)", source, flags=re.MULTILINE))
            assert name.split("[")[0] in functions, node


def test_scenario_nodes_name_real_tests() -> None:
    assert len({scenario.key for scenario in testing.SCENARIOS}) == len(testing.SCENARIOS)
    for scenario in testing.SCENARIOS:
        assert scenario.nodes
        _assert_nodes_exist(scenario.nodes)
    # The brief's four fault-injection cases all have a scenario.
    assert {"timeout", "bad_json", "rate_limit", "model_change"} <= set(testing.SCENARIOS_BY_KEY)


def test_feature_catalogue_covers_the_core_build() -> None:
    assert [feature.key for feature in testing.FEATURES] == [
        "fake",
        "live",
        "timeout",
        "retries",
        "budget",
        "fallback",
    ]
    for feature in testing.FEATURES:
        assert feature.nodes and feature.meaning and feature.live
        _assert_nodes_exist(feature.nodes)


def test_node_matching_covers_files_and_parameters() -> None:
    def case(node: str, outcome: str = "passed") -> testing.CaseResult:
        return testing.CaseResult(node, node.split("::")[0], node, outcome, 0.0)

    cases = [
        case("tests/test_fake_provider.py::test_a"),
        case("tests/test_x.py::test_p[one]"),
        case("tests/test_x.py::test_p[two]", "failed"),
        case("tests/test_other.py::test_z"),
    ]
    assert len(testing.cases_for(("tests/test_fake_provider.py",), cases)) == 1
    assert len(testing.cases_for(("tests/test_x.py::test_p",), cases)) == 2
    assert testing.nodes_outcome(("tests/test_x.py::test_p",), cases) == "failed"
    assert testing.nodes_outcome(("tests/test_fake_provider.py",), cases) == "passed"
    assert testing.nodes_outcome(("tests/test_missing.py",), cases) is None


def test_scenario_outcome_combines_case_results() -> None:
    scenario = testing.SCENARIOS_BY_KEY["circuit_breaker"]
    node = scenario.nodes[0]
    passed = testing.CaseResult(node, "tests/test_fault_matrix.py", "x", "passed", 0.1)
    failed = testing.CaseResult(node, "tests/test_fault_matrix.py", "x", "failed", 0.1)
    assert testing.scenario_outcome(scenario, [passed]) == "passed"
    assert testing.scenario_outcome(scenario, [passed, failed]) == "failed"
    assert testing.scenario_outcome(scenario, []) is None
    secret = testing.SCENARIOS_BY_KEY["secret_safety"]
    param = testing.CaseResult(f"{secret.nodes[0]}[generation]", "f", "x", "passed", 0.1)
    assert testing.scenario_outcome(secret, [param]) == "passed"


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------


def test_progress_and_junit_parsing(tmp_path: Path) -> None:
    assert testing.progress_from_line("....... [ 45%]") == 45
    assert testing.progress_from_line("no progress here") is None
    report = tmp_path / "junit.xml"
    report.write_text(
        """<testsuites><testsuite>
        <testcase classname="tests.test_a" name="test_ok" time="0.01"/>
        <testcase classname="tests.test_a" name="test_bad" time="0.02">
          <failure message="assert 1 == 2">trace</failure></testcase>
        <testcase classname="tests.test_b" name="test_skip[x]" time="0">
          <skipped message="no docker"/></testcase>
        </testsuite></testsuites>""",
        encoding="utf-8",
    )
    cases = testing.parse_junit(report)
    assert [case.outcome for case in cases] == ["passed", "failed", "skipped"]
    assert cases[1].node == "tests/test_a.py::test_bad"
    assert cases[1].message == "assert 1 == 2"
    assert testing.parse_junit(tmp_path / "missing.xml") == []


def test_run_steps_executes_a_real_pytest_step(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_tiny.py").write_text(
        "def test_one():\n    assert True\n\n"
        "def test_two():\n    assert 1 == 2\n",
        encoding="utf-8",
    )
    lines: list[str] = []
    result = testing.run_steps(
        "tiny",
        [testing.Step("tiny", "pytest", ("tests/test_tiny.py",))],
        on_line=lines.append,
        root=tmp_path,
        python=sys.executable,
    )
    assert not result.passed
    assert result.counts() == {"passed": 1, "failed": 1, "skipped": 0, "error": 0}
    assert any("1 failed" in line for line in lines)
    summary = result.summary()
    assert summary["result"] == "fail" and summary["passed"] == 1


def test_run_history_is_bounded(tmp_path: Path) -> None:
    path = tmp_path / "runs.json"
    result = testing.RunResult("demo", "2026-01-01T00:00:00+00:00", 1.0, [], [])
    for _ in range(testing.RUN_HISTORY_LIMIT + 5):
        testing.save_run(result, path)
    history = testing.load_history(path)
    assert len(history) == testing.RUN_HISTORY_LIMIT
    assert history[0]["result"] == "pass"
    path.write_text("not json", encoding="utf-8")
    assert testing.load_history(path) == []


def test_runner_never_updates_regression_baselines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UPDATE_REGRESSION_BASELINES", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--lf")
    env = testing._environment()
    assert env["UPDATE_REGRESSION_BASELINES"] == "0"
    assert "PYTEST_ADDOPTS" not in env


def test_runner_hides_console_and_gateway_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DASHBOARD_PASSWORD", "DASHBOARD_ADMIN_API_KEY", "OPENAI_API_KEY",
                 "SECURITY_API_KEYS", "DATABASE_URL", "PORT", "SERVICEDESK_PASSWORD"):
        monkeypatch.setenv(name, "x" * 20)
    env = testing._environment()
    assert not {"DASHBOARD_PASSWORD", "DASHBOARD_ADMIN_API_KEY", "OPENAI_API_KEY",
                "SECURITY_API_KEYS", "DATABASE_URL", "PORT", "SERVICEDESK_PASSWORD"} & set(env)
    assert "PATH" in env or "Path" in env


# --------------------------------------------------------------------------
# Load engine
# --------------------------------------------------------------------------


def test_percentile_uses_nearest_rank() -> None:
    values = [float(value) for value in range(1, 101)]
    assert testing.percentile(values, 50) == 50
    assert testing.percentile(values, 95) == 95
    assert testing.percentile([], 50) is None


def test_load_test_classifies_and_summarises() -> None:
    def send(index: int) -> testing.LoadOutcome:
        if index % 5 == 4:
            return testing.LoadOutcome(429)
        if index == 7:
            raise RuntimeError("boom")
        return testing.LoadOutcome(200, "fake", index == 0, 0.001)

    seen: list[testing.LoadSample] = []
    samples = testing.run_load_test(send, total=20, concurrency=4, on_sample=seen.append)
    assert [sample.index for sample in samples] == list(range(20))
    assert len(seen) == 20
    summary = testing.load_summary(samples, elapsed_s=2.0)
    assert summary["rate_limited"] == 4
    assert summary["errors"] == 1
    assert summary["ok"] == 15
    assert summary["fallbacks"] == 1
    assert summary["throughput_rps"] == 10
    assert summary["cost_usd"] == pytest.approx(0.015)
    with pytest.raises(ValueError):
        testing.run_load_test(send, total=0, concurrency=1)


# --------------------------------------------------------------------------
# Client probes (business endpoints only)
# --------------------------------------------------------------------------


def test_client_generate_and_fault_send_expected_bodies() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"provider": "fake"},
            headers={"X-Request-ID": "abcdef123456", "X-Internal": "drop-me"},
        )

    with ApiClient(_settings(), transport=httpx.MockTransport(handler)) as client:
        probe = client.generate("hello", provider="fake", model="fake-small", max_tokens=32)
        assert probe.status_code == 200 and probe.payload == {"provider": "fake"}
        assert probe.headers == {"x-request-id": "abcdef123456"}
        client.summarize_message("My laptop will not start", provider="fake")
    first = json.loads(seen[0].content)
    assert seen[0].url.path == "/api/v1/generate"
    assert first["messages"] == [{"role": "user", "content": "hello"}]
    assert first["provider"] == "fake" and first["max_tokens"] == 32
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert seen[1].url.path == "/api/v1/helpdesk/summarize"
    assert json.loads(seen[1].content) == {"message": "My laptop will not start", "provider": "fake"}


def test_client_probe_reports_errors_instead_of_raising() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "provider_not_found"}})

    with ApiClient(_settings(), transport=httpx.MockTransport(handler)) as client:
        probe = client.generate("hi", provider="missing")
    assert probe.status_code == 404
    assert probe.payload == {"error": {"code": "provider_not_found"}}


def test_client_probe_refuses_admin_writes_and_unsafe_headers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("must not be called")

    with ApiClient(_settings(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DashboardApiError):
            client.probe("POST", "/providers")
        with pytest.raises(DashboardApiError):
            client.probe("DELETE", "/requests")
        with pytest.raises(DashboardApiError):
            client.probe("GET", "/requests", headers={"Authorization": "Bearer x"})
        with pytest.raises(DashboardApiError):
            client.probe("GET", "/requests", headers={"X-Request-ID": "bad id!"})
        with pytest.raises(DashboardApiError):
            client.generate("hi", provider="Bad Name")


def test_client_probe_maps_transport_failures() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with ApiClient(_settings(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DashboardApiError) as captured:
            client.generate("hi")
    assert captured.value.code == "api_unreachable"
    assert KEY not in str(captured.value)


# --------------------------------------------------------------------------
# Contract checks against a scripted fake API
# --------------------------------------------------------------------------


def test_contract_checks_against_scripted_responses() -> None:
    logged: list[str] = []

    def probe(method, path, *, json=None, params=None, origin=False, auth=True, headers=None, text=False):
        def reply(status, payload=None, body="", hdrs=None):
            return testing.Probe(status, payload, body or "", 5.0, hdrs or {})

        if path == "/health/live":
            return reply(200, {"status": "ok"})
        if path == "/health/ready":
            return reply(200, {"status": "ready", "checks": {}})
        if path == "/generate":
            if headers:
                return reply(200, {}, hdrs={"x-request-id": headers["X-Request-ID"]})
            if not json.get("messages"):
                return reply(422, {"error": {"code": "validation_error"}})
            if json.get("provider") == "nosuchprovider":
                return reply(404, {"error": {"code": "provider_not_found"}})
            if json.get("model"):
                return reply(400, {"error": {"code": "provider_invalid_request"}})
            logged.append("rid-1")
            return reply(200, {"provider": "fake", "fallback_used": False, "request_id": "rid-1"})
        if path == "/helpdesk/summarize":
            if len(json["message"]) < 10:
                return reply(422, {})
            return reply(200, {"summary": {"category": "network"}, "extraction": "deterministic"})
        if path == "/requests":
            if not auth:
                return reply(401, {})
            items = [{"request_id": rid} for rid in logged]
            return reply(200, {"items": items}, body=str(items))
        if path == "/monitoring/summary":
            return reply(200, {"totals": {"requests": 3}})
        if path == "/monitoring/metrics":
            return reply(200, None, body="ai_adapter_requests_total 3")
        if path == "/model-versions":
            return reply(200, {"models": [{}, {}]})
        raise AssertionError(path)

    results = testing.run_contract_checks(probe)
    assert len(results) == len(testing.CHECKS)
    failures = [result for result in results if result.outcome != "pass"]
    assert failures == []


# --------------------------------------------------------------------------
# Stored data: local result stores and the Excel workbook
# --------------------------------------------------------------------------


def test_record_store_uses_data_dir_and_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(tmp_path))
    assert testing.records_file("load_tests") == tmp_path / "dashboard_load_tests.json"
    testing.append_records("load_tests", [{"n": 1}])
    testing.append_records("load_tests", [{"n": 2}])
    assert [row["n"] for row in testing.load_records("load_tests")] == [2, 1]
    with pytest.raises(ValueError):
        testing.records_file("../escape")


def test_excel_workbook_has_one_styled_sheet_per_table(tmp_path: Path) -> None:
    from io import BytesIO

    from dashboard import storage
    from openpyxl import load_workbook

    data = storage.build_workbook(
        {
            "Requests": [{"request_id": "abc", "providers_tried": ["fake", "openai"]}],
            "Load tests": [],
        },
        notes=[("Requests", "One row per request.")],
    )
    workbook = load_workbook(BytesIO(data))
    assert workbook.sheetnames == ["About", "Requests", "Load tests"]
    requests = workbook["Requests"]
    assert [cell.value for cell in requests[1]] == ["request_id", "providers_tried"]
    assert requests["B2"].value == "fake, openai"
    assert requests["A1"].font.bold and requests.freeze_panes == "A2"
    assert workbook["Load tests"]["A1"].value == "No data recorded yet."
    assert workbook["About"]["B4"].value == "One row per request."
    saved = storage.save_workbook(data, tmp_path / "out.xlsx")
    assert saved.read_bytes() == data


# --------------------------------------------------------------------------
# Route animation: read from real gateway replies
# --------------------------------------------------------------------------


def _titles(stages):
    return [(stage.title, stage.tone) for stage in stages]


def test_route_for_a_normal_ticket() -> None:
    from dashboard.animation import route_stages

    body = {"selected_provider": "openai", "provider": "openai", "providers_tried": ["openai"],
            "retry_count": 0, "extraction": "provider", "missing_fields": []}
    stages = route_stages("helpdesk", 200, body)
    assert _titles(stages)[-3:] == [
        ("Provider: Groq (live AI)", "ok"), ("Answer check", "ok"), ("Reply", "ok"),
    ]


def test_route_shows_retries_and_the_backup() -> None:
    from dashboard.animation import route_stages

    body = {"selected_provider": "faults", "provider": "fake", "providers_tried": ["faults", "fake"],
            "retry_count": 2, "fallback_used": True, "fallback_reason": "provider_unavailable",
            "extraction": "provider", "missing_fields": []}
    stages = route_stages("helpdesk", 200, body)
    failed = next(s for s in stages if s.title == "Provider: Fault simulator")
    assert failed.tone == "bad" and "could not be reached" in failed.detail
    assert "2 retries" in failed.detail
    assert ("Backup: Simulated AI", "ok") in _titles(stages)


def test_route_shows_rule_based_extraction() -> None:
    from dashboard.animation import route_stages

    body = {"selected_provider": "faults", "provider": "faults", "providers_tried": ["faults"],
            "retry_count": 0, "extraction": "deterministic", "extraction_reason": "ai_invalid_json",
            "missing_fields": ["priority"]}
    stages = route_stages("helpdesk", 200, body)
    check = next(s for s in stages if s.title == "Answer check")
    assert check.tone == "warn" and "rules filled the ticket" in check.detail
    assert "1 field(s) left empty" in stages[-1].detail


def test_route_stops_at_the_gate_or_model_check() -> None:
    from dashboard.animation import route_stages

    refused = route_stages("helpdesk", 429, {"error": {"code": "rate_limit_exceeded"}})
    assert _titles(refused) == [("Application", "info"), ("Gate checks", "bad"), ("Reply", "bad")]
    retired = route_stages("generate", 400, {"error": {"code": "model_retired"}})
    assert ("Model approval", "bad") in _titles(retired)


def test_route_html_escapes_text() -> None:
    from dashboard.animation import Stage, architecture_html, route_html

    page = route_html([Stage("<b>x</b>", "<script>alert(1)</script>", "ok")])
    assert "<script>alert" not in page and "&lt;script&gt;" in page
    assert "default" in architecture_html("openai", ["openai", "fake", "faults"])


def test_examples_can_be_edited_and_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dashboard import examples

    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(tmp_path))
    assert len(examples.load_examples()) == len(examples.DEFAULT_EXAMPLES)
    examples.save_examples([
        {"name": "Mouse", "message": "My mouse stopped working this morning."},
        {"name": "Too short", "message": "hi"},
        {"name": "Mouse", "message": "Duplicate name is dropped."},
    ])
    assert examples.load_examples() == [
        {"name": "Mouse", "message": "My mouse stopped working this morning."}
    ]
    examples.reset_examples()
    assert len(examples.load_examples()) == len(examples.DEFAULT_EXAMPLES)


def test_client_refuses_admin_changes_outside_the_allow_list() -> None:
    import httpx

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"effective": {}, "models": []})

    client = ApiClient(
        DashboardSettings(api_base_url="http://api.test", admin_api_key=SecretStr("a" * 32)),
        transport=httpx.MockTransport(handler),
    )
    client.reset_circuits()
    client.change_runtime({"timeout_seconds": 3})
    client.remove_model("openai", "openai/gpt-oss-20b")
    assert seen == [
        ("POST", "/api/v1/admin/runtime/circuits/reset"),
        ("PATCH", "/api/v1/admin/runtime"),
        ("DELETE", "/api/v1/model-versions/openai/openai/gpt-oss-20b"),
    ]
    for bad in (lambda: client._control("POST", "/admin/keys"),
                lambda: client._control("DELETE", "/requests"),
                lambda: client.remove_model("openai", "../secrets")):
        with pytest.raises(DashboardApiError):
            bad()
    assert len(seen) == 3
