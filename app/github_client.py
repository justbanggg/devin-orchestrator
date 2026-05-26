"""Thin wrapper around the GitHub REST API.

We use httpx directly rather than PyGithub for two reasons:
  1. The surface area we need is tiny (3 endpoints).
  2. httpx plays well with our async stack — no thread offloads.

Each call is timed by endpoint so the Datadog dashboard can show
"GitHub API healthy?" alongside Devin and orchestrator latencies.
"""

from __future__ import annotations

import functools
import logging
import time
from typing import Any

import httpx

from .config import settings
from .metrics import github_api_latency_seconds

log = logging.getLogger(__name__)

_API = "https://api.github.com"


class GitHubError(RuntimeError):
    pass


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _track(endpoint: str):
    def decorator(fn):
        @functools.wraps(fn)
        async def wrapped(*args, **kwargs):
            t0 = time.perf_counter()
            outcome = "ok"
            try:
                return await fn(*args, **kwargs)
            except Exception:
                outcome = "error"
                raise
            finally:
                github_api_latency_seconds.labels(
                    endpoint=endpoint, outcome=outcome
                ).observe(time.perf_counter() - t0)
        return wrapped
    return decorator


@_track("create_issue")
async def create_issue(
    title: str, body: str, labels: list[str] | None = None
) -> dict[str, Any] | None:
    """File an issue. Returns the API response, or None when not configured."""
    if settings.github_token.startswith("ghp_replace") or not settings.github_token:
        log.warning("github: token unset, skipping create_issue")
        return None
    url = f"{_API}/repos/{settings.github_repo}/issues"
    payload: dict[str, Any] = {"title": title, "body": body}
    if labels:
        payload["labels"] = labels
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json=payload, headers=_headers())
    if resp.status_code >= 400:
        raise GitHubError(f"create_issue: {resp.status_code} {resp.text}")
    return resp.json()


@_track("comment_on_issue")
async def comment_on_issue(issue_number: int, body: str) -> None:
    if settings.github_token.startswith("ghp_replace") or not settings.github_token:
        log.warning("github: token unset, skipping comment_on_issue")
        return
    url = (
        f"{_API}/repos/{settings.github_repo}/issues/{issue_number}/comments"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json={"body": body}, headers=_headers())
    if resp.status_code >= 400:
        raise GitHubError(f"comment_on_issue: {resp.status_code} {resp.text}")


@_track("list_open_issues_with_label")
async def list_open_issues_with_label(label: str) -> list[dict[str, Any]]:
    if settings.github_token.startswith("ghp_replace") or not settings.github_token:
        return []
    url = f"{_API}/repos/{settings.github_repo}/issues"
    params = {"labels": label, "state": "open", "per_page": "100"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params, headers=_headers())
    if resp.status_code >= 400:
        raise GitHubError(f"list_open_issues: {resp.status_code} {resp.text}")
    return resp.json()
