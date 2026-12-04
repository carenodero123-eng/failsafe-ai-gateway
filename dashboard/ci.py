"""Latest results of the automated test suite from GitHub Actions.

The full suite needs real hardware (its timing tests assume a normal CPU), so
the hosted console shows the most recent run of the project's CI workflow
instead of running the suite itself. Only public, read-only GitHub API
endpoints are used; no token is sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

REPOSITORY = "carenodero123-eng/failsafe-ai-gateway"
_API = "https://api.github.com"


@dataclass(frozen=True)
class CiStep:
    name: str
    conclusion: str | None


@dataclass(frozen=True)
class CiRun:
    title: str
    commit: str
    conclusion: str | None
    status: str
    started_at: str
    url: str
    steps: list[CiStep] = field(default_factory=list)


class CiUnavailable(Exception):
    """GitHub could not be reached or returned something unexpected."""


def latest_run(*, branch: str = "main", timeout: float = 8.0) -> CiRun:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "failsafe-console"}
    try:
        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=False) as http:
            runs = http.get(
                f"{_API}/repos/{REPOSITORY}/actions/runs",
                params={"branch": branch, "per_page": 1},
            )
            runs.raise_for_status()
            items = runs.json().get("workflow_runs") or []
            if not items:
                raise CiUnavailable("No CI runs found yet.")
            run = items[0]
            jobs = http.get(f"{_API}/repos/{REPOSITORY}/actions/runs/{run['id']}/jobs")
            jobs.raise_for_status()
            steps = [
                CiStep(str(step.get("name", ""))[:120], step.get("conclusion"))
                for job in jobs.json().get("jobs") or []
                for step in job.get("steps") or []
            ]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        raise CiUnavailable(f"GitHub could not be reached ({type(error).__name__}).") from None
    return CiRun(
        title=str(run.get("display_title", ""))[:200],
        commit=str(run.get("head_sha", ""))[:7],
        conclusion=run.get("conclusion"),
        status=str(run.get("status", "")),
        started_at=str(run.get("run_started_at") or run.get("created_at") or ""),
        url=str(run.get("html_url", "")),
        steps=steps,
    )
