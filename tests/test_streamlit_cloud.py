"""The console can run on Streamlit Community Cloud from requirements.txt alone."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = (ROOT / "requirements.txt").read_bytes()


def _required_packages() -> set[str]:
    text = REQUIREMENTS.decode("utf-8")
    names = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.add(line.split(">")[0].split("=")[0].split("<")[0].strip().lower())
    return names


def test_requirements_file_is_plain_utf8_without_local_or_git_installs() -> None:
    assert not REQUIREMENTS.startswith((b"\xff\xfe", b"\xfe\xff"))  # not UTF-16
    text = REQUIREMENTS.decode("utf-8")
    assert "git+" not in text and "-e " not in text.split("#")[0]
    assert {"streamlit", "httpx", "pydantic", "openpyxl"} <= _required_packages()


def test_console_imports_only_the_standard_library_and_required_packages() -> None:
    allowed = _required_packages() | {"dashboard"}
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    for path in (ROOT / "dashboard").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                assert top in stdlib or top in allowed, f"{path.name} imports {name}"


def test_console_config_does_not_pin_a_local_address() -> None:
    lines = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8").splitlines()
    settings = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    assert not any(line.split("=")[0].strip() in {"address", "port"} for line in settings)


def test_app_adds_the_repository_root_to_the_import_path() -> None:
    source = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    assert source.index("sys.path.insert(0, _ROOT)") < source.index("from dashboard import")
