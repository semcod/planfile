"""Fail-closed outbound batches for the CLI, using existing sync operations."""

from __future__ import annotations

import logging
import time
import traceback
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from planfile.sync.deadline import (
    SyncDeadline,
    SyncDeadlineExceededError,
    bind_backend_deadline,
    resolve_inbound_deadline,
)
from planfile.sync.operations import (
    _bind_sync_state,
    _create_new_ticket,
    _record_backend_ref,
    _save_sync_results,
    _ticket_external_id,
    _update_existing_ticket,
    _validate_ticket_binding,
    console,
)
from planfile.sync.receipts import (
    latest_ticket_receipts,
    publish_intent,
    record_receipt,
    successful_receipts_index,
)
from planfile.sync.workspace_tracking import protected_ticket

logger = logging.getLogger(__name__)


def _is_rate_limit_error(error: Exception) -> bool:
    """Recognize primary, secondary and abuse-limit provider responses."""
    from planfile.sync.operations import _is_rate_limit_error as provider_rate_limit
    return provider_rate_limit(error)


def _retry_after_seconds(error: Exception) -> int | None:
    """Extract GitHub's retry hint without exposing provider response data."""
    headers = getattr(error, "headers", None) or {}
    retry_after = next(
        (value for key, value in headers.items() if str(key).lower() == "retry-after"), None
    )
    if retry_after is not None:
        try:
            return max(0, int(float(retry_after)))
        except (TypeError, ValueError, OverflowError):
            pass
    reset = next(
        (value for key, value in headers.items() if str(key).lower() == "x-ratelimit-reset"), None
    )
    try:
        return max(0, int(float(reset) - time.time())) if reset is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _external_reference(value: object) -> dict[str, str]:
    """Extract only stable identity fields from a provider result."""
    if isinstance(value, dict):
        source = value
        getter = source.get
    else:
        def getter(key: str):
            return getattr(value, key, None)
    return {
        key: str(item)
        for key in ("id", "url", "key")
        if (item := getter(key)) is not None and str(item).strip()
    }


def _recover_lost_create(
    backend,
    ticket: dict,
    ticket_id: str,
    integration_name: str,
) -> tuple[str, dict[str, str]] | None:
    """Recover one committed create from a unique repository-scoped marker."""
    search = getattr(backend, "search_tickets", None)
    if not callable(search):
        return None
    metadata = (ticket.get("metadata") or {}).copy()
    marker = str(metadata.get("planfile_id") or ticket_id).strip()
    if not marker:
        return None
    try:
        matches = list(search(marker) or [])
    except SyncDeadlineExceededError:
        raise
    except Exception as error:
        logger.debug("Remote ticket search for marker %s failed: %s", marker, error)
        return None
    if len(matches) != 1:
        return None
    reference = _external_reference(matches[0])
    remote_id = reference.get("id")
    if not remote_id:
        return None
    candidate = {"id": ticket_id, "sync": {integration_name: reference}}
    try:
        _validate_ticket_binding(candidate, integration_name, backend)
    except ValueError:
        return None
    return remote_id, reference


def _bound_node(ticket: dict, integration_name: str) -> str | None:
    if integration_name != "github":
        return None
    ref = (ticket.get("sync") or {}).get("github")
    if not isinstance(ref, dict):
        return None
    nodes = [ref[key] for key in ("node", "node_id") if key in ref]
    if not nodes:
        return None
    if not isinstance(nodes[0], str) or not nodes[0].strip() or nodes[0] != nodes[-1]:
        raise RuntimeError("sync_readback_node_mismatch")
    return nodes[0]


def _issue_guard(backend, ticket: dict, integration_name: str, remote_id: str):
    node = _bound_node(ticket, integration_name)
    if node is None:
        return nullcontext()
    bind = getattr(backend, "bind_issue_node", None)
    if not callable(bind):
        raise RuntimeError("sync_readback_node_mismatch")
    return bind(remote_id, node)


def _verify_remote_readback(
    backend,
    ticket: dict,
    ticket_id: str,
    integration_name: str,
    remote_id: str,
    *,
    check_title: bool = True,
    use_observed: bool = False,
) -> dict[str, str] | None:
    """Verify a provider readback when the backend exposes a getter.

    Backends without ``get_ticket`` remain compatible, but the caller does not
    treat the local mapping as proof of remote state. A present getter is
    fail-closed: an unavailable or mismatched readback turns the batch outcome
    into a failure and the durable mapping is retained for a safe retry.

    When ``use_observed`` is True and the backend already observed this exact
    remote issue during the current pass's inbound pull, reuse that snapshot
    to avoid redundant per-ticket GET requests and preserve procache entries.
    """
    remote = None
    if use_observed:
        observed_getter = getattr(backend, "observed_ticket", None)
        if callable(observed_getter):
            remote = observed_getter(str(remote_id))
    if remote is None:
        getter = getattr(backend, "get_ticket", None)
        if not callable(getter):
            return None
        try:
            remote = getter(str(remote_id))
        except SyncDeadlineExceededError:
            raise
        except Exception as exc:
            raise RuntimeError("sync_readback_failed") from exc
    reference = _external_reference(remote)
    if reference.get("id") != str(remote_id):
        raise RuntimeError("sync_readback_id_mismatch")
    _validate_ticket_binding(
        {"id": ticket_id, "sync": {integration_name: reference}},
        integration_name,
        backend,
    )
    node = _bound_node(ticket, integration_name)
    if node is not None and getattr(remote, "metadata", {}).get("node_id") != node:
        raise RuntimeError("sync_readback_node_mismatch")
    expected_name = ticket.get("name") or ticket.get("title")
    actual_name = None
    if isinstance(remote, dict):
        actual_name = remote.get("name") or remote.get("title")
    else:
        actual_name = getattr(remote, "name", None) or getattr(remote, "title", None)
    if check_title and expected_name and actual_name and str(expected_name) != str(actual_name):
        raise RuntimeError("sync_readback_title_mismatch")
    if getattr(backend, "_managed_description_projection", False) is True:
        desired = ticket.get("description") if "description" in ticket else ticket.get("body")
        if desired is not None:
            actual = remote.get("description") if isinstance(remote, dict) else getattr(remote, "description", None)
            actual, desired = str(actual or "").strip(), str(desired).strip()
            if actual != desired:
                matches = getattr(backend, "matches_description_echo", None)
                if integration_name != "github" or not callable(matches) or matches(remote, desired) is not True:
                    raise RuntimeError("sync_readback_description_mismatch")
    # Only backends declaring a lifecycle projection opt into this contract.
    # Looking it up on the class avoids fabricating a capability on mocks.
    projector = getattr(type(backend), "project_remote_status", None)
    if callable(projector) and ticket.get("status"):
        expected_status = backend.project_remote_status(ticket["status"])
        if expected_status is None:
            raise ValueError("sync_github_status_unsupported")
        actual_status = remote.get("status") if isinstance(remote, dict) else getattr(remote, "status", None)
        if actual_status != expected_status:
            raise RuntimeError("sync_readback_status_mismatch")
    return reference


def _observed_ticket_matches_outbound(
    backend,
    ticket: dict,
    ticket_id: str,
    integration_name: str,
    remote_id: str,
) -> dict[str, str] | None:
    """Return verified reference when this pass's inbound observation already matches outbound state."""
    if getattr(backend, "_managed_description_projection", False) is not True:
        return None
    observed_getter = getattr(backend, "observed_ticket", None)
    if not callable(observed_getter):
        return None
    remote = observed_getter(str(remote_id))
    if remote is None:
        return None
    try:
        reference = _verify_remote_readback(
            backend,
            ticket,
            ticket_id,
            integration_name,
            str(remote_id),
            check_title=not getattr(backend, "preserves_remote_titles", False),
            use_observed=True,
        )
    except (RuntimeError, ValueError):
        return None
    if reference is None:
        return None

    canonical_labels_fn = getattr(backend, "_canonical_labels", None)
    if callable(canonical_labels_fn) and (ticket.get("labels") is not None or ticket.get("priority")):
        desired_labels = set(canonical_labels_fn(ticket.get("labels"), ticket.get("priority")))
        raw_remote_labels = (
            remote.get("labels") if isinstance(remote, dict) else getattr(remote, "labels", None)
        ) or []
        remote_labels = {getattr(lbl, "name", str(lbl)) for lbl in raw_remote_labels}
        if desired_labels != remote_labels:
            return None

    desired_assignee = ticket.get("assignee")
    if desired_assignee:
        remote_assignee = (
            remote.get("assignee") if isinstance(remote, dict) else getattr(remote, "assignee", None)
        )
        remote_login = (
            getattr(remote_assignee, "login", None)
            if remote_assignee and not isinstance(remote_assignee, str)
            else remote_assignee
        )
        if str(desired_assignee) != str(remote_login or ""):
            return None

    return reference


_HISTORICAL_SPRINT_PREFIXES = ("history-", "archive-")


def _is_supported_publication(ticket: dict) -> bool:
    """Keep explicit VALLM publications alive in archived history."""
    source = ticket.get("source")
    if isinstance(source, dict):
        if "vallm" in str(source.get("tool") or "").lower():
            return True
    name = str(ticket.get("name") or ticket.get("title") or "").lower()
    if "vallm" in name:
        return True
    for label in ticket.get("labels") or []:
        if "vallm" in str(label).lower():
            return True
    return False


def _in_history(ticket: dict, sprint: str | None = None) -> bool:
    sprint = str(
        sprint or ticket.get("sprint") or ticket.get("_planfile_sprint") or ""
    ).strip().lower()
    return sprint.startswith(_HISTORICAL_SPRINT_PREFIXES)


def _skip_unmapped_inactive(ticket: dict, sprint: str | None = None) -> bool:
    """Do not create a tracker issue for an archived/history local-only ticket."""
    return _in_history(ticket, sprint) and not _is_supported_publication(ticket)


@dataclass(frozen=True)
class _PreviewMappings:
    """Supply the outbound resolver with one local snapshot for the whole preview."""

    ticket_map: dict
    repository: str | None

    def get_remote_id(self, ticket_id: str) -> str | None:
        value = self.ticket_map.get(ticket_id)
        return str(value) if value is not None else None

    def github_issue(self, ticket_id: str, ticket: dict) -> str | None:
        from planfile.sync.publication_status import extract_github_issue_binding

        issue = _ticket_external_id(ticket, ticket_id, "github", self)
        if issue is None:
            return None

        # Validate all explicit references against the number the write path would use.
        link = (ticket.get("sync") or {}).get("github") or {}
        if not isinstance(link, dict) or not self.repository:
            raise ValueError("Missing GitHub binding")
        legacy = ticket.get("external_id") if ticket.get("backend") == "github" else None
        for claim in (link.get("id"), legacy):
            if claim not in (None, "") and str(claim) != issue:
                raise ValueError("Conflicting GitHub issue numbers")
        reference = {"repository": self.repository, **link, "id": issue}
        _, number = extract_github_issue_binding(
            {"sync": {"github": reference}}, expected_repository=self.repository
        )
        if number is None or str(number) != issue:
            raise ValueError("Invalid GitHub reference")
        return issue


@dataclass(frozen=True)
class OutboundSyncResult:
    """Stable machine-readable outcome categories for one outbound batch."""

    succeeded: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    planned: tuple[str, ...] = ()
    created: tuple[str, ...] = ()
    reused: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()

    @property
    def skipped(self) -> tuple[str, ...]:
        """Tickets intentionally excluded from repository publication."""
        return getattr(self, "_skipped", ())

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-safe result without provider responses or secrets."""
        return {
            "created": list(self.created),
            "reused": list(self.reused),
            "updated": list(self.updated),
            "failed": list(self.failed),
            "planned": list(self.planned),
            "succeeded": list(self.succeeded),
        }


class OutboundSyncError(RuntimeError):
    """Partial failure raised after preserving successful synchronization state."""

    def __init__(
        self,
        integration_name: str,
        result: OutboundSyncResult,
        retry_after: int | None = None,
        *, rate_limited: bool = False,
    ):
        self.result = result
        self.retry_after = retry_after
        self.rate_limited = rate_limited
        retry_hint = f"; retry after {retry_after}s" if retry_after is not None else ""
        super().__init__(
            f"{integration_name} sync failed for {len(result.failed)} ticket(s) "
            f"({len(result.succeeded)} succeeded): {', '.join(result.failed)}{retry_hint}"
        )


def _raise_outbound_deadline(
    error: SyncDeadlineExceededError,
    active_deadline: SyncDeadline | None,
    completed: list[str],
    pending: list[str],
) -> None:
    """Re-raise deadline expiry with accurate completed/pending outbound ticket sets."""
    raise SyncDeadlineExceededError(
        stage=error.stage,
        timeout_seconds=(
            active_deadline.timeout_seconds
            if active_deadline is not None
            else error.timeout_seconds
        ),
        elapsed_seconds=(
            active_deadline.elapsed()
            if active_deadline is not None
            else error.elapsed_seconds
        ),
        completed_tickets=completed,
        pending_tickets=pending,
    ) from error


def sync_to_external(
    backend,
    tickets,
    dry_run: bool,
    store,
    integration_name: str,
    v1_source_file=None,
    v1_data=None,
    *,
    timeout_seconds: float | None = None,
    deadline: SyncDeadline | None = None,
    skip_inactive_unmapped: bool = False,
    ticket_sprints: dict[str, str] | None = None,
) -> OutboundSyncResult:
    """Attempt each outbound ticket, save successes, then report any failures."""
    active_deadline = (
        deadline
        if deadline is not None
        else resolve_inbound_deadline(timeout_seconds, backend)
        if timeout_seconds is not None
        else None
    )
    all_ids = [tid for tid, _ in tickets]
    with bind_backend_deadline(backend, active_deadline) if active_deadline is not None else nullcontext():
        try:
            if active_deadline is not None:
                active_deadline.set_stage("outbound_bind")
                active_deadline.check("outbound_bind", pending_tickets=all_ids)
            sync_state = _bind_sync_state(
                Path(store.base_dir), integration_name, backend, dry_run=dry_run
            )
            ticket_map = {}
            succeeded = []
            created = []
            reused = []
            updated = []
            failed = []
            planned = []
            skipped = []
            rate_limit_retry_after = None
            rate_limited = False
            latest = (
                latest_ticket_receipts(Path(store.base_dir), integration_name, sync_state.repository)
                if sync_state.repository
                else {}
            )
            prior_by_key = (
                successful_receipts_index(Path(store.base_dir), integration_name)
                if not dry_run
                else {}
            )
            known_remote_ids: dict[str, str] | None = None
            preview_mappings = None
            get_last_sync = getattr(sync_state, "get_last_sync", None)
            if callable(get_last_sync):
                try:
                    raw_state = get_last_sync()
                    if dry_run and integration_name == "github" and isinstance(raw_state, dict):
                        mappings = raw_state.get("ticket_map", {})
                        if isinstance(mappings, dict):
                            preview_mappings = _PreviewMappings(mappings, sync_state.repository)
                    if isinstance(raw_state, dict) and isinstance(raw_state.get("ticket_map"), dict):
                        known_remote_ids = {
                            str(k): str(v) for k, v in raw_state["ticket_map"].items()
                        }
                except Exception:
                    known_remote_ids = None
            dirty_tickets: list[tuple[str, dict]] = []

            def _save_state_if_changed(tid: str, remote_id_str: str) -> None:
                if known_remote_ids is not None and known_remote_ids.get(tid) == remote_id_str:
                    return
                sync_state.save_sync({tid: remote_id_str})
                if known_remote_ids is not None:
                    known_remote_ids[tid] = remote_id_str

            def _record_ref_and_persist_if_changed(
                tkt: dict, tid: str, ref: object, remote_id_str: str
            ) -> None:
                before_sync = deepcopy((tkt.get("sync") or {}).get(integration_name))
                before_legacy = (tkt.get("external_id"), tkt.get("backend"))
                _record_backend_ref(tkt, integration_name, ref, remote_id_str)
                after_sync = (tkt.get("sync") or {}).get(integration_name)
                after_legacy = (tkt.get("external_id"), tkt.get("backend"))
                if after_sync != before_sync or (
                    v1_source_file is not None and after_legacy != before_legacy
                ):
                    dirty_tickets.append((tid, tkt))
                    _save_sync_results(store, v1_source_file, v1_data, tickets=[(tid, tkt)])

            def _receipt_already_current(
                tid: str,
                intent_obj: dict,
                remote_id_str: str,
                remote_url: str | None,
                remote_key: str | None,
            ) -> bool:
                cur = latest.get(tid)
                if not isinstance(cur, dict):
                    return False
                if (
                    cur.get("idempotency_key") != intent_obj["idempotency_key"]
                    or cur.get("outcome") != "succeeded"
                    or cur.get("error_type") is not None
                ):
                    return False
                for field, value in (
                    ("remote_id", remote_id_str),
                    ("remote_url", remote_url),
                    ("remote_key", remote_key),
                ):
                    if value and cur.get(field) and str(value) != str(cur.get(field)):
                        return False
                return True

            if integration_name == "github":
                publishable = []
                for tid, ticket in tickets:
                    if protected_ticket(sync_state.repository, ticket):
                        skipped.append(tid)
                    else:
                        publishable.append((tid, ticket))
                tickets = publishable
                all_ids = [tid for tid, _ in tickets]

            if not dry_run and tickets:
                preflight = getattr(backend, "preflight", None)
                if callable(preflight):
                    if active_deadline is not None:
                        active_deadline.set_stage("outbound_preflight")
                        active_deadline.check("outbound_preflight", pending_tickets=all_ids)
                    preflight(tickets)
        except SyncDeadlineExceededError as error:
            _raise_outbound_deadline(error, active_deadline, [], all_ids)

        for idx, (ticket_id, ticket) in enumerate(tickets):
            sprint = (ticket_sprints or {}).get(ticket_id)
            if dry_run:
                issue = None
                if integration_name == "github" and _in_history(ticket, sprint):
                    from planfile.sync.github import GitHubBackend

                    try:
                        if preview_mappings is None:
                            raise ValueError("Missing mapping snapshot")
                        issue = preview_mappings.github_issue(ticket_id, ticket)
                    except ValueError:
                        skipped.append(ticket_id)
                        console.print(f"  ↷ Skipped invalid GitHub mapping: {ticket_id}")
                        continue
                    if (
                        issue
                        and GitHubBackend.project_remote_status(ticket.get("status")) == "closed"
                    ):
                        planned.append(ticket_id)
                        console.print(f"  Would close GitHub issue #{issue} for {ticket_id}")
                        continue
                if (
                    skip_inactive_unmapped
                    and issue is None
                    and _skip_unmapped_inactive(ticket, sprint)
                ):
                    skipped.append(ticket_id)
                    console.print(f"  ↷ Skipped unmapped inactive ticket: {ticket_id}")
                    continue
                planned.append(ticket_id)
                ticket_name = ticket.get("name") or ticket.get("title", "No title")
                console.print(f"  Would create/update: {ticket_id} - {ticket_name}")
                continue
            intent = publish_intent(ticket_id, ticket, integration_name, sync_state.repository)
            external_id = _ticket_external_id(ticket, ticket_id, integration_name, sync_state)
            operation = "update" if external_id else "create"
            prior = prior_by_key.get(intent["idempotency_key"])
            if (
                skip_inactive_unmapped
                and operation == "create"
                and external_id is None
                and prior is None
                and _skip_unmapped_inactive(ticket, sprint)
            ):
                skipped.append(ticket_id)
                console.print(f"  ↷ Skipped unmapped inactive ticket: {ticket_id}")
                continue
            pending_ids = [tid for tid, _ in tickets[idx:]]
            if active_deadline is not None:
                active_deadline.set_stage("outbound_publish")
                active_deadline.check(
                    "outbound_publish",
                    completed_tickets=succeeded,
                    pending_tickets=pending_ids,
                )
            # Create is the dangerous non-idempotent operation. Native stores have
            # a durable receipt projection for updates too; retain legacy v1's
            # historical replay behaviour until its source file is migrated.
            try:
                _validate_ticket_binding(ticket, integration_name, backend)
                embedded_id = ((ticket.get('sync') or {}).get(integration_name) or {}).get('id')
                if embedded_id and external_id and str(embedded_id) != str(external_id):
                    raise RuntimeError('sync_receipt_mapping_conflict')
                if prior is not None and (operation == "create" or v1_source_file is None):
                    receipt_id = str(prior.get("remote_id") or "")
                    if external_id and receipt_id and str(external_id) != receipt_id:
                        raise RuntimeError("sync_receipt_mapping_conflict")
                    external_id = external_id or receipt_id
                    if not external_id:
                        raise RuntimeError("sync_receipt_remote_id_missing")
                    try:
                        current_receipt = latest.get(ticket_id)
                        if current_receipt and (current_receipt.get('payload_digest') != intent['payload_digest']
                                                or current_receipt.get('outcome') != 'succeeded'):
                            raise RuntimeError('sync_receipt_payload_superseded')
                        verified = _verify_remote_readback(
                            backend, ticket, ticket_id, integration_name, str(external_id),
                            check_title=not getattr(backend, "preserves_remote_titles", False),
                            use_observed=True,
                        )
                    except RuntimeError as exc:
                        if str(exc) not in {"sync_readback_status_mismatch", "sync_readback_description_mismatch", "sync_receipt_payload_superseded"}:
                            raise
                        # The receipt binds identity, not current payload/lifecycle. Reuse
                        # that exact issue for repair and verify the update below.
                        operation = "update"
                    else:
                        if verified:
                            _save_state_if_changed(ticket_id, str(external_id))
                            _record_ref_and_persist_if_changed(ticket, ticket_id, verified, str(external_id))
                        if not _receipt_already_current(
                            ticket_id,
                            intent,
                            str(external_id),
                            prior.get("remote_url"),
                            prior.get("remote_key"),
                        ):
                            recorded, _ = record_receipt(
                                Path(store.base_dir), intent, operation=operation, outcome="succeeded",
                                remote_id=str(external_id), remote_url=prior.get("remote_url"),
                                remote_key=prior.get("remote_key"),
                            )
                            prior_by_key[intent["idempotency_key"]] = recorded
                            latest[ticket_id] = recorded
                        reused.append(ticket_id)
                        succeeded.append(ticket_id)
                        console.print(f"  ↺ Reused publication: {ticket_id} ({prior['receipt_id'][:12]})")
                        continue
                if external_id:
                    matched_ref = (
                        _observed_ticket_matches_outbound(
                            backend, ticket, ticket_id, integration_name, str(external_id)
                        )
                        if v1_source_file is None
                        else None
                    )
                    if matched_ref is not None:
                        _save_state_if_changed(ticket_id, str(external_id))
                        _record_ref_and_persist_if_changed(ticket, ticket_id, matched_ref, str(external_id))
                        if not _receipt_already_current(
                            ticket_id,
                            intent,
                            str(external_id),
                            matched_ref.get("url"),
                            matched_ref.get("key"),
                        ):
                            recorded, _ = record_receipt(
                                Path(store.base_dir),
                                intent,
                                operation=operation,
                                outcome="succeeded",
                                remote_id=str(external_id),
                                remote_url=matched_ref.get("url"),
                                remote_key=matched_ref.get("key"),
                                error_type=None,
                            )
                            prior_by_key[intent["idempotency_key"]] = recorded
                            latest[ticket_id] = recorded
                        reused.append(ticket_id)
                        succeeded.append(ticket_id)
                        continue
                    with _issue_guard(backend, ticket, integration_name, external_id):
                        update_kind = _update_existing_ticket(
                            backend, ticket, ticket_id, external_id, integration_name, sync_state
                        )
                else:
                    if _bound_node(ticket, integration_name) is not None:
                        # A known issue without a usable mapping must never become a second issue.
                        raise RuntimeError("sync_readback_node_mismatch")
                    try:
                        new_id, new_ticket = _create_new_ticket(
                            backend, ticket, ticket_id, integration_name, sync_state, ticket_map
                        )
                    except Exception as error:
                        if isinstance(error, SyncDeadlineExceededError) or _is_rate_limit_error(error):
                            raise
                        recovered = _recover_lost_create(
                            backend,
                            ticket,
                            ticket_id,
                            integration_name,
                        )
                        if recovered is None:
                            raise
                        recovered_id, recovered_ref = recovered
                        verified_ref = _verify_remote_readback(
                            backend,
                            ticket,
                            ticket_id,
                            integration_name,
                            recovered_id,
                        )
                        if verified_ref:
                            recovered_ref = verified_ref
                        ticket_map[ticket_id] = recovered_id
                        _record_backend_ref(ticket, integration_name, recovered_ref, recovered_id)
                        console.print(f"  ↺ Recovered existing: {ticket_id} → {recovered_id}")
                        reused.append(ticket_id)
                        try:
                            sync_state.save_sync({ticket_id: str(recovered_id)})
                            _save_sync_results(store, v1_source_file, v1_data, tickets=[(ticket_id, ticket)])
                        except OSError:
                            raise
                        record_receipt(
                            Path(store.base_dir),
                            intent,
                            operation=operation,
                            outcome="succeeded",
                            remote_id=str(recovered_id),
                            remote_url=recovered_ref.get("url"),
                            remote_key=recovered_ref.get("key"),
                            error_type=None,
                        )
                        succeeded.append(ticket_id)
                        continue
                    # Verify before recording or announcing success: create_ticket
                    # returning without raising is not proof an issue exists at
                    # that id (e.g. a lost-response retry, or a dedup match that
                    # resolved to something unexpected). A rejection here (raises)
                    # must reach the ticket_id's except-handler below without
                    # touching ticket["sync"], so an unverified id is never
                    # persisted. A backend without get_ticket verifies as None,
                    # which is the pre-existing "trust the create response" path.
                    new_verified_ref = _verify_remote_readback(
                        backend, ticket, ticket_id, integration_name, str(new_id)
                    )
                    _record_backend_ref(
                        ticket, integration_name, new_verified_ref or new_ticket, new_id
                    )
                    console.print(f"  ✓ Created: {ticket_id} → {new_id}")
                    created.append(ticket_id)
                    succeeded.append(ticket_id)
                    new_reference = (ticket.get("sync") or {}).get(integration_name) or {}
                    try:
                        sync_state.save_sync({ticket_id: str(new_id)})
                        _save_sync_results(store, v1_source_file, v1_data, tickets=[(ticket_id, ticket)])
                    except OSError:
                        raise
                    record_receipt(
                        Path(store.base_dir),
                        intent,
                        operation=operation,
                        outcome="succeeded",
                        remote_id=str(new_reference.get("id") or new_id or "") or None,
                        remote_url=new_reference.get("url"),
                        remote_key=new_reference.get("key"),
                        error_type=None,
                    )
                    continue
                reference = (ticket.get("sync") or {}).get(integration_name) or {}
                verified_ref = _verify_remote_readback(
                    backend,
                    ticket,
                    ticket_id,
                    integration_name,
                    str(reference.get("id") or external_id or ""),
                    # Only an actual update may preserve a tracker-owned title.
                    # A missing mapped issue creates a replacement, which must
                    # still pass the normal create title verification.
                    check_title=(update_kind != "updated"
                                 or not getattr(backend, "preserves_remote_titles", False)),
                )
                if verified_ref:
                    reference = verified_ref
                    _record_backend_ref(ticket, integration_name, verified_ref, str(reference["id"]))
                try:
                    _save_sync_results(store, v1_source_file, v1_data, tickets=[(ticket_id, ticket)])
                except OSError:
                    raise
                (created if update_kind == "created" else updated).append(ticket_id)
                succeeded.append(ticket_id)
                record_receipt(
                    Path(store.base_dir),
                    intent,
                    operation=operation,
                    outcome="succeeded",
                    remote_id=str(reference.get("id") or external_id or "") or None,
                    remote_url=reference.get("url"),
                    remote_key=reference.get("key"),
                    error_type=None,
                )
            except Exception as error:
                if isinstance(error, SyncDeadlineExceededError):
                    ticket_map.pop(ticket_id, None)
                    if not dry_run and succeeded and idx > 0:
                        _save_sync_results(store, v1_source_file, v1_data, tickets=tickets[:idx])
                    _raise_outbound_deadline(error, active_deadline, succeeded, pending_ids)
                if isinstance(error, OSError):
                    raise
                failed.append(ticket_id)
                # A create or recovery attempt may have set ticket_map[ticket_id]
                # before a later readback check rejected the result (e.g. the
                # resolved id turned out to be a pull request, not the issue it
                # was supposed to be). Drop it so the unverified id is neither
                # persisted to sync_state nor reported on the failure receipt.
                rejected_id = ticket_map.pop(ticket_id, None)
                console.print(f"  ✗ Failed to sync {ticket_id}: {error}")
                record_receipt(
                    Path(store.base_dir),
                    intent,
                    operation=operation,
                    outcome="failed",
                    remote_id=external_id or rejected_id,
                    remote_url=None,
                    remote_key=None,
                    error_type=type(error).__name__,
                )
                if _is_rate_limit_error(error):
                    rate_limited = True
                    rate_limit_retry_after = _retry_after_seconds(error)
                    console.print("    GitHub rate/abuse limit reached; stopping batch for safe retry.")
                    if rate_limit_retry_after is not None:
                        console.print(f"    Retry after approximately {rate_limit_retry_after}s.")
                    break
                if "403" not in str(error) and "Forbidden" not in str(error):
                    console.print(f"    [dim]Error details: {traceback.format_exc()}[/dim]")

        if not dry_run and tickets and (dirty_tickets or v1_source_file is not None or created or updated):
            _save_sync_results(
                store,
                v1_source_file,
                v1_data,
                tickets=tickets if (v1_source_file is not None or created or updated) else dirty_tickets,
            )

    result = OutboundSyncResult(
        succeeded=tuple(succeeded),
        created=tuple(created),
        reused=tuple(reused),
        updated=tuple(updated),
        failed=tuple(failed),
        planned=tuple(planned),
    )
    object.__setattr__(result, "_skipped", tuple(skipped))
    if failed:
        raise OutboundSyncError(integration_name, result, rate_limit_retry_after,
                                rate_limited=rate_limited)
    return result
