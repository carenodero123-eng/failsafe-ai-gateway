"""Optional password gate for the operations console.

When the console is hosted online (for example on Render) it holds the admin
API key, so anyone who can open it can read admin data and fire load tests.
Setting ``DASHBOARD_PASSWORD`` puts a sign-in screen in front of every page.
Locally, with no password set, the console opens directly as before.
``DASHBOARD_REQUIRE_PASSWORD=true`` makes a missing password an error instead
of an open console, so a hosted deployment fails closed.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping

MIN_PASSWORD_LENGTH = 8
_TRUE = {"1", "true", "yes", "on"}


class AccessConfigurationError(ValueError):
    """The password settings are unsafe or inconsistent."""


def configured_password(environ: Mapping[str, str] | None = None) -> str | None:
    """Return the console password, or ``None`` when the console is open."""

    source = os.environ if environ is None else environ
    password = source.get("DASHBOARD_PASSWORD", "").strip()
    required = source.get("DASHBOARD_REQUIRE_PASSWORD", "false").strip().lower() in _TRUE
    if not password:
        if required:
            raise AccessConfigurationError(
                "DASHBOARD_PASSWORD must be set: this console requires a password."
            )
        return None
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccessConfigurationError(
            f"DASHBOARD_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    return password


def password_matches(given: str, expected: str) -> bool:
    """Compare in constant time so the check leaks nothing through timing."""

    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))
