"""Confirm a relative due event from the merge time that GitHub reports."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import requests

from planfile.relative_due import RelativeDueError, confirm_event, evaluate
from planfile.sync.github_token import resolve_github_token

if TYPE_CHECKING:
    from planfile import Planfile

_MERGED_PR = re.compile(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)#merged")
_TIMEOUT_SECONDS = 15


def _read_pull_request(owner: str, repository: str, number: str) -> dict[str, Any]:
    headers = {"Accept": "application/vnd.github+json"}
    token = resolve_github_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = requests.get(
            f"https://api.github.com/repos/{owner}/{repository}/pulls/{number}",
            headers=headers,
            timeout=_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
        payload = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError) as exc:
        raise RelativeDueError(f"GitHub could not be read: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise RelativeDueError(f"GitHub could not be read: HTTP {response.status_code}")
    expected = f"https://github.com/{owner}/{repository}/pull/{number}"
    if not isinstance(payload, dict) or str(payload.get("html_url")).lower() != expected.lower():
        raise RelativeDueError("GitHub returned another pull request")
    return payload


def confirm_merge(pf: Planfile, ticket_id: str, *, actor: str) -> dict[str, Any]:
    """Confirm the awaited merge. An open pull request records nothing and the ticket keeps waiting."""
    report = evaluate(pf, ticket_id)
    if report["state"] == "none":
        raise RelativeDueError("the ticket has no relative due rule")
    match = _MERGED_PR.fullmatch(report["after"])
    if match is None:
        raise RelativeDueError("the rule does not wait for https://github.com/OWNER/REPOSITORY/pull/NUMBER#merged")
    if report["event"] is not None:
        return report
    pull_request = _read_pull_request(*match.groups())
    merged_at = pull_request.get("merged_at")
    if not merged_at:
        if pull_request.get("state") == "closed":
            raise RelativeDueError("the pull request was closed without a merge")
        return report
    reference = report["after"].removesuffix("#merged")
    return confirm_event(pf, ticket_id, at=merged_at, reference=reference, actor=actor)
