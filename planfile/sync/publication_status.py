"""Read back GitHub publication evidence without scheduling a delivery."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from planfile.core.claim_receipts import authoritative_store_identity
from planfile.core.models import Ticket
from planfile.integrations.config import IntegrationConfig
from planfile.sync.auto import is_ingested_ticket, ticket_repository
from planfile.sync.receipts import latest_publication_attempt, publish_intent
from planfile.sync.retry import RetryQueue
from planfile.utils.repository import normalize_repository

_POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]{0,19}$")


def _parse_positive_issue_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if _POSITIVE_INT_RE.fullmatch(text):
            return int(text)
    return None


def _parse_github_issue_url(value: Any) -> tuple[str | None, int | None, bool]:
    """Return ``(repository, issue_number, invalid_explicit_url)`` for a GitHub issue URL."""
    if not isinstance(value, str) or not value.strip():
        return None, None, False
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None, None, True
    if parts.scheme != "https" or (parts.hostname or "").lower() != "github.com":
        return None, None, True
    if parts.query or parts.fragment:
        return None, None, True
    segments = [seg for seg in parts.path.split("/") if seg]
    if len(segments) != 4 or segments[2].lower() != "issues":
        return None, None, True
    num = _parse_positive_issue_number(segments[3])
    if num is None:
        return None, None, True
    try:
        repo = normalize_repository(f"{segments[0]}/{segments[1]}")
    except ValueError:
        return None, None, True
    return repo, num, False


def extract_github_issue_binding(
    ticket: Ticket | Mapping[str, Any],
    *,
    expected_repository: str | None = None,
) -> tuple[str | None, int | None]:
    """Extract a validated ``(repository, issue_number)`` binding from ``sync.github``."""
    sync = ticket.sync if isinstance(ticket, Ticket) else ticket.get("sync")
    if not isinstance(sync, Mapping):
        return None, None
    github = sync.get("github")
    if not isinstance(github, Mapping):
        return None, None

    repo_candidates: set[str] = set()
    issue_candidates: set[int] = set()

    for raw_url in (github.get("url"), github.get("html_url")):
        url_repo, url_issue, bad_url = _parse_github_issue_url(raw_url)
        if bad_url:
            return None, None
        if url_repo is not None:
            repo_candidates.add(url_repo)
        if url_issue is not None:
            issue_candidates.add(url_issue)

    for key_field in ("repository", "repo"):
        raw_repo = github.get(key_field)
        if isinstance(raw_repo, str) and raw_repo.strip():
            try:
                norm_repo = normalize_repository(raw_repo)
            except ValueError:
                return None, None
            if norm_repo:
                repo_candidates.add(norm_repo)

    raw_key = github.get("key")
    if isinstance(raw_key, str) and "#" in raw_key:
        key_repo_raw, key_num_raw = raw_key.split("#", 1)
        try:
            norm_key_repo = normalize_repository(key_repo_raw)
        except ValueError:
            return None, None
        key_num = _parse_positive_issue_number(key_num_raw)
        if norm_key_repo:
            repo_candidates.add(norm_key_repo)
        if key_num is not None:
            issue_candidates.add(key_num)

    for num_field in ("issue_number", "number", "id"):
        if github.get(num_field) is None or github.get(num_field) == "":
            continue
        parsed_num = _parse_positive_issue_number(github.get(num_field))
        if parsed_num is not None:
            issue_candidates.add(parsed_num)

    if len(issue_candidates) != 1:
        return None, None
    if not repo_candidates:
        fallback_repo = ticket_repository(ticket)
        if fallback_repo:
            try:
                norm_fallback = normalize_repository(fallback_repo)
            except ValueError:
                return None, None
            if norm_fallback:
                repo_candidates.add(norm_fallback)
    if len(repo_candidates) != 1:
        return None, None

    bound_repo = next(iter(repo_candidates))
    bound_issue = next(iter(issue_candidates))
    if expected_repository is not None:
        normalized_expected = normalize_repository(expected_repository)
        if normalized_expected and bound_repo != normalized_expected:
            return None, None
    return bound_repo, bound_issue


def _confirmed_url(receipt: dict, repository: str) -> str | None:
    number = receipt.get("remote_id")
    url = receipt.get("remote_url")
    if not isinstance(number, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", number):
        return None
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    path = f"/{repository}/issues/{number}"
    if (parts.scheme != "https" or parts.netloc != "github.com" or parts.path.lower() != path
            or parts.query or parts.fragment):
        return None
    key = receipt.get("remote_key")
    if not isinstance(key, str) or key.lower() != f"{repository}#{number}":
        return None
    return "https://github.com" + path


def github_publication_status(store, ticket: Ticket) -> dict:
    """Project the current payload's receipt and retry state for one ticket."""
    config = IntegrationConfig(str(store.project_dir))
    repo = normalize_repository(ticket_repository(ticket) or config.get_integration_config("github").get("repo"))
    store_identity = authoritative_store_identity(store)
    revision = (
        ticket.updated_at.isoformat()
        if isinstance(ticket.updated_at, datetime)
        else (str(ticket.updated_at) if ticket.updated_at else None)
    )
    ingested = is_ingested_ticket(ticket)
    sync_direction = (
        "inbound"
        if ingested
        else ("outbound" if "github" in (ticket.integration or []) else "none")
    )
    _, bound_issue = extract_github_issue_binding(ticket, expected_repository=repo)
    result = {
        "schema": "planfile.github-publication-status/v1",
        "ticket_id": ticket.id,
        "store_identity": store_identity,
        "repository": repo,
        "issue_number": bound_issue,
        "revision": revision,
        "sync_direction": sync_direction,
        "state": "not_configured",
    }
    if ingested:
        return {**result, "state": "imported"}
    if "github" not in (ticket.integration or []):
        return {**result, "state": "local_only"}
    if repo is None:
        return result

    directory = Path(store.base_dir)
    intent = publish_intent(ticket.id, ticket.model_dump(mode="json"), "github", repo)
    result.update(state="unconfirmed", payload_digest=intent["payload_digest"])
    receipt = latest_publication_attempt(directory, intent)
    if receipt and receipt.get("outcome") == "succeeded":
        url = _confirmed_url(receipt, repo)
        if url is not None:
            return {
                **result,
                "state": "published",
                "issue_number": int(receipt["remote_id"]),
                "url": url,
                "receipt_id": receipt["receipt_id"],
                "recorded_at": receipt["recorded_at"],
            }

    queue = RetryQueue(directory)
    job = next((entry for entry in queue.entries(ticket.id)
                if entry["repository"] == repo and entry["payload_digest"] == intent["payload_digest"]), None)
    if job is not None and job["state"] in {"pending", "running", "failed"}:
        result.update(
            state={"pending": "queued", "running": "sending", "failed": "retry_pending"}[job["state"]],
            attempts=job["attempts"],
            next_attempt_at=max(job["next_attempt_at"], job["lease_until"] or 0, queue.cooldowns().get(repo, 0)),
        )
    error = (receipt or {}).get("error_type") or (job or {}).get("last_error")
    if isinstance(error, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", error):
        result["error_code"] = error
    return result
