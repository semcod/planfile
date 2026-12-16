"""Read back GitHub publication evidence without scheduling a delivery."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from planfile.core.models import Ticket
from planfile.integrations.config import IntegrationConfig
from planfile.sync.auto import is_ingested_ticket, ticket_repository
from planfile.sync.receipts import latest_publication_attempt, publish_intent
from planfile.sync.retry import RetryQueue
from planfile.utils.repository import normalize_repository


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
    result = {"schema": "planfile.github-publication-status/v1", "ticket_id": ticket.id,
              "repository": repo, "state": "not_configured"}
    if is_ingested_ticket(ticket):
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
            return {**result, "state": "published", "url": url, "receipt_id": receipt["receipt_id"],
                    "recorded_at": receipt["recorded_at"]}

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
