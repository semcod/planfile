"""Local completion enqueue; only an explicitly invoked worker may publish."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from planfile.core.configuration import ConfigurationManager
from planfile.sync.receipts import (
    latest_succeeded_ticket_receipts_readonly,
    publish_intent,
    successful_receipt_keys_readonly,
)
from planfile.sync.state import normalize_repository

LOCAL_COMPLETION_KEY = '_planfile_local_completion'


def _completion_repository(store) -> str | None:
    # Reuse the safe config reader: no dotenv/environment mutation or credentials.
    manager = ConfigurationManager(SimpleNamespace(store=store))
    github = manager._integration_values().get('github') or {}
    policy = github.get('sync') or {}
    if not isinstance(policy, dict) or policy.get('enqueue_on_done') is not True:
        return None
    repository = normalize_repository(github.get('repo'))
    if not repository:
        raise ValueError('sync_completion_repository_missing')
    return repository


def local_only_completion(ticket) -> bool:
    """Read the durable explicit local-only completion decision."""
    return bool(ticket is not None and (ticket.sync or {}).get(LOCAL_COMPLETION_KEY) is True)


def enqueue_completion(store, ticket) -> bool:
    """Coalesce a committed done payload into the existing local retry journal."""
    if ticket is None or ticket.status != 'done':
        return False
    if local_only_completion(ticket):
        from planfile.sync.retry import RetryQueue
        RetryQueue(store.base_dir).cancel_ticket(ticket.id)
        return False
    if 'github' not in (ticket.integration or []):
        return False
    repository = _completion_repository(store)
    if repository is None:
        return False
    from planfile.sync.retry import RetryQueue

    RetryQueue(store.base_dir).enqueue(repository, ticket.id, ticket.model_dump(mode='json'))
    return True


def _parse_iso(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def reconcile_completions(pf, queue, repository, *, dry_run=False, now=None, ticket_ids=None) -> list[str]:
    """Recover commit/enqueue crash gaps within one opted-in project.

    Same-digest pending, failed, running and succeeded records are untouched.
    Delivery is still bounded/fenced by the retry worker. This local recovery
    scan does not itself authorize a network operation.
    """
    configured = _completion_repository(pf.store)
    if configured is None:
        return []
    if configured != repository:
        raise ValueError('sync_completion_repository_changed')
    base_dir = Path(pf.store.base_dir)
    succeeded_keys = successful_receipt_keys_readonly(base_dir, 'github', repository)
    latest_succeeded = latest_succeeded_ticket_receipts_readonly(base_dir, 'github', repository)
    pending = []
    selected = None if ticket_ids is None else set(ticket_ids)
    for observed in pf.list_tickets(sprint='all', status='done'):
        if selected is not None and observed.id not in selected:
            continue
        # Read the current revision under the same lock as completion enqueue.
        # A stale scan must not replace a newer queued edit or reset its retry.
        with nullcontext() if dry_run else pf.store.mutation_lock():
            ticket = pf.get_ticket(observed.id, repair_index=False)
            if ticket is None or ticket.status != 'done' or 'github' not in (ticket.integration or []) or local_only_completion(ticket):
                continue
            payload = ticket.model_dump(mode='json')
            intent = publish_intent(ticket.id, payload, 'github', repository)
            digest = intent['payload_digest']
            old = next((j for j in queue.entries(ticket.id) if j['repository'] == repository), None)
            # Terminal succeeded retry entries and tickets already covered by a
            # current durable receipt must not be resurrected by periodic recovery.
            if old is not None and (old['state'] == 'succeeded' or old['payload_digest'] == digest):
                continue
            if intent['idempotency_key'] in succeeded_keys:
                continue
            prior_success = latest_succeeded.get(ticket.id)
            if prior_success is not None:
                receipt_ts = _parse_iso(prior_success.get('recorded_at'))
                ticket_ts = _parse_iso(ticket.updated_at)
                if receipt_ts is not None and ticket_ts is not None and receipt_ts >= ticket_ts:
                    continue
            pending.append(ticket.id)
            if not dry_run:
                queue.enqueue(repository, ticket.id, payload, now=now)
    return pending
