"""Contract checks for the GitHub Codespaces setup."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))
START = (ROOT / ".devcontainer" / "start.sh").read_text(encoding="utf-8")


def test_codespace_uses_the_project_python_and_installs_the_project() -> None:
    assert CONFIG["image"].endswith("python:3.14")
    assert "pip install -e '.[dev]'" in CONFIG["postCreateCommand"]
    assert CONFIG["postStartCommand"] == "bash .devcontainer/start.sh"


def test_codespace_forwards_console_and_api() -> None:
    assert set(CONFIG["forwardPorts"]) == {8000, 8501}
    assert CONFIG["portsAttributes"]["8501"]["onAutoForward"] == "openBrowser"


def test_start_script_runs_gateway_and_console_with_demo_features() -> None:
    for needle in (
        "uvicorn app.main:app",
        "streamlit run dashboard/app.py --server.port 8501",
        "FAULT_SIMULATOR_ENABLED=true",
        "FAKE_PROVIDER_STRUCTURED_OUTPUT=true",
        "MODEL_VERSION_MANIFEST=config/model_versions.groq.json",
    ):
        assert needle in START


def test_groq_key_comes_only_from_a_codespaces_secret() -> None:
    assert "GROQ_API_KEY" in CONFIG["secrets"]
    assert 'OPENAI_API_KEY="$GROQ_API_KEY"' in START
    assert "gsk_" not in START
    # The console never receives the provider key.
    assert START.index("unset OPENAI_API_KEY GROQ_API_KEY") < START.index("streamlit run")


def test_shell_scripts_keep_unix_line_endings() -> None:
    assert "*.sh text eol=lf" in (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert b"\r\n" not in (ROOT / ".devcontainer" / "start.sh").read_bytes()
