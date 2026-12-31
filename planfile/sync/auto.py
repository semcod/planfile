"""Automatic publishing for API-created tickets (ticket-374).

The CLI has always published a ticket to the integrations named on the ticket,
but the REST API only wrote it locally.  A caller using the API therefore had to
remember ``planfile sync``; the ticket stayed invisible until some later fleet
run happened to select it.  These helpers give the API the same default as
``planfile ticket create``: when the project has a valid remote integration,
publish the ticket immediately, and retain a durable retry when the provider is
unavailable.

No network work is done while the request is being handled.  The API schedules
``run_auto_sync`` as a background task after it has returned the local ticket.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ERROR_CODE_RE = re.compile(r"[A-Za-z0-9_]{1,80}")

_INGEST_LABEL_PREFIXES = (
    "external-key:",
    "github-issue-ingest:",
    "github-issue:",
)


def _get(ticket: Any, key: str, default: Any = None) -> Any:
    if isinstance(ticket, dict):
        return ticket.get(key, default)
    return getattr(ticket, key, default)


def ticket_repository(ticket: Any) -> str | None:
    """Resolve a GitHub repository from an explicit mapping or a routing label."""
    sync = _get(ticket, "sync") or {}
    if isinstance(sync, dict):
        github = sync.get("github") if isinstance(sync.get("github"), dict) else {}
        for key in ("repository", "repo"):
            value = github.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        url = github.get("url")
        if isinstance(url, str) and "github.com/" in url and "/issues/" in url:
            return url.split("github.com/", 1)[1].split("/issues/", 1)[0]

    for label in _get(ticket, "labels") or []:
        text = str(label).strip()
        for prefix in ("github-repository:", "repository:"):
            if not text.startswith(prefix):
                continue
            value = text[len(prefix) :].strip()
            if value.count("/") == 1 and all(part for part in value.split("/", 1)):
                return value
    return None


def is_ingested_ticket(ticket: Any) -> bool:
    """True for tickets that already represent a remote record.

    Re-publishing one of these would create a second issue for the same work or
    feed an update back into the tracker that produced it.
    """
    return any(
        str(label).startswith(_INGEST_LABEL_PREFIXES) for label in (_get(ticket, "labels") or [])
    )


def _remote_targets(ticket: Any) -> list[str]:
    raw = _get(ticket, "integration") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(name) for name in raw if str(name) and str(name) != "markdown"]


def auto_sync_targets(project_dir: str | Path, ticket: Any) -> list[str]:
    """Return the configured remote integrations a ticket should reach."""
    if is_ingested_ticket(ticket):
        return []
    targets = _remote_targets(ticket)
    if not targets:
        return []

    from planfile.integrations.config import IntegrationConfig

    config = IntegrationConfig(str(project_dir))
    config.load_configs()
    selected: list[str] = []
    for name in targets:
        if config.validate_integration(name):
            selected.append(name)
        elif name == "github" and ticket_repository(ticket):
            # A per-ticket repository is enough to route one issue. The default
            # project repository remains optional for multi-repository stores.
            selected.append(name)
    return selected


def _configured_backend(config: Any, integration: str, ticket: Any):
    if integration == "github":
        repository = ticket_repository(ticket)
        if repository:
            integrations = config.config.setdefault("integrations", {})
            github = dict(integrations.get("github") or {})
            github["repo"] = repository
            integrations["github"] = github
    return config.get_integration_backend(integration)


def _auto_sync_error_code(exc: Exception) -> str:
    """Return a safe diagnostic code for retry logs without leaking raw messages."""
    if isinstance(exc, ValueError):
        from planfile.sync.github_token import MISSING_GITHUB_AUTH_MESSAGE

        message = str(exc).strip()
        if message == MISSING_GITHUB_AUTH_MESSAGE:
            return "github_token_missing"
        if _ERROR_CODE_RE.fullmatch(message):
            return message
    return type(exc).__name__[:80]


def _sync_one(
    *,
    pf: Any,
    config: Any,
    integration: str,
    ticket: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    from planfile.sync.outbound import sync_to_external
    from planfile.sync.retry import RetryQueue, retry_hint

    entry: dict[str, Any] = {"integration": integration, "state": "skipped"}
    queue = None
    job = None
    if integration == "github":
        repository = ticket_repository(ticket)
        if not repository:
            entry["error"] = "sync_repository_missing"
            return entry
        queue = RetryQueue(Path(pf.store.base_dir))
        queue.enqueue(repository, str(ticket.id), payload)
        job = queue.claim(repository=repository, ticket_id=str(ticket.id))
        if job is None:
            entry["state"] = "queued"
            return entry

    try:
        backend = _configured_backend(config, integration, ticket)
        outcome = sync_to_external(
            backend, [(str(ticket.id), payload)], False, pf.store, integration
        )
    except Exception as exc:  # a provider failure must not erase the local ticket
        error_code = _auto_sync_error_code(exc)
        entry["state"] = "failed"
        entry["error"] = error_code
        if queue is not None and job is not None:
            queue.finish(job, error=error_code, retry_after=retry_hint(exc))
        return entry

    if outcome.failed:
        entry["state"] = "failed"
        entry["error"] = "sync_failed"
        if queue is not None and job is not None:
            queue.finish(job, error="sync_failed")
        return entry

    entry["state"] = "succeeded"
    entry["created"] = list(outcome.created)
    entry["reused"] = list(outcome.reused)
    entry["updated"] = list(outcome.updated)
    if queue is not None and job is not None:
        queue.finish(job)
    return entry


def run_auto_sync(project_dir: str | Path, ticket_id: str) -> dict[str, Any]:
    """Publish one ticket to every configured remote integration.

    The function is deliberately safe to call from a background task: failures
    are recorded in the durable retry journal and reported, never raised into a
    completed HTTP request.
    """
    from planfile import Planfile
    from planfile.integrations.config import IntegrationConfig

    pf = Planfile(str(project_dir))
    ticket = pf.get_ticket(ticket_id)
    if ticket is None:
        return {"ticket": ticket_id, "skipped": "missing_ticket"}

    targets = auto_sync_targets(project_dir, ticket)
    if not targets:
        return {"ticket": ticket_id, "skipped": "no_remote_integration"}

    config = IntegrationConfig(str(project_dir))
    config.load_configs()
    payload = ticket.model_dump(mode="json")
    report: dict[str, Any] = {"ticket": ticket_id, "integrations": []}
    for integration in targets:
        entry = _sync_one(
            pf=pf,
            config=config,
            integration=integration,
            ticket=ticket,
            payload=payload,
        )
        report["integrations"].append(entry)
        if entry.get("state") == "failed":
            logger.warning(
                "ticket %s auto-sync to %s failed: %s",
                ticket_id,
                integration,
                entry.get("error"),
            )
    return report
